from __future__ import annotations

import email
import email.header
import imaplib
import ipaddress
import os
import re
import socket
import ssl
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError
from email.message import Message
from threading import Lock
from typing import Callable, Optional, TypeAlias

from bs4 import BeautifulSoup

from ..models.models import MailMeta, ScanResult, ScanStats
from ..config.config import AppConfig, IMAPConfig, Mode, Provider, RateLimitConfig
from ..i18n import t
from ..utils.logger import log

# ---------------------------------------------------------------------------
# Type Aliases (Clean Code Optimizasyonu)
# ---------------------------------------------------------------------------
IMAPConnection: TypeAlias = imaplib.IMAP4 | imaplib.IMAP4_SSL

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
# 25 KB altındaki maillerin gövdesi, header ile aynı anda çekilir.
# (Double fetch maliyetini düşürmek için eklendi)
SMALL_MAIL_THRESHOLD_BYTES = 25 * 1024 

_UID_RE = re.compile(r"UID\s+(\d+)", re.IGNORECASE)
_SIZE_RE = re.compile(r"RFC822\.SIZE\s+(\d+)", re.IGNORECASE)
_UNSUB_URL_RE = re.compile(r"<(https?://[^>]+)>", re.IGNORECASE)

# Known trash folder names across providers/locales. Used only as a fallback
# when the server does not advertise the RFC 6154 \Trash special-use flag.
_TRASH_FOLDER_NAMES = frozenset({
    "trash",
    "bin",
    "deleted",
    "deleted items",
    "deleted messages",
    "deleted mail",
    "papierkorb",
    "gelöschte objekte",
    "gelöschte elemente",
    "çöp kutusu",
    "çöp",
    "silinmiş",
    "silinmiş öğeler",
    "papelera",
    "eliminados",
    "eliminadas",
    "elementos eliminados",
    "corbeille",
    "éléments supprimés",
    "courrier supprimé",
    "cestino",
    "elementi eliminati",
    "prullenbak",
    "verwijderde items",
    "kosz",
    "elementy usunięte",
    "lixeira",
    "itens excluídos",
    "excluídos",
    "корзина",
    "удаленные",
    "удалённые",
    "ゴミ箱",
})
_TRASH_FOLDER_TOKENS = (
    "trash",
    "deleted",
    "papierkorb",
    "gelöscht",
    "çöp",
    "silin",
    "papelera",
    "eliminad",
    "corbeille",
    "supprim",
    "cestino",
    "eliminat",
    "prullenbak",
    "lixeira",
    "excluíd",
    "корзин",
    "удал",
    "ゴミ箱",
)


def _folder_matches_trash_name(name: str) -> bool:
    """Return True when a mailbox name looks like a trash/deleted folder."""
    normalized = name.strip().strip('"').replace("\\", "/").casefold()
    if not normalized:
        return False
    segments = [normalized]
    for sep in ("/", "."):
        if sep in normalized:
            segment = normalized.rsplit(sep, 1)[-1].strip()
            if segment:
                segments.append(segment)
    for segment in segments:
        if segment in _TRASH_FOLDER_NAMES:
            return True
        if any(token in segment for token in _TRASH_FOLDER_TOKENS):
            return True
    return False


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def chunk_list(lst: list, n: int):
    """Yield successive *n*-sized chunks from *lst*."""
    for i in range(0, len(lst), n):
        yield lst[i : i + n]


class _PlaintextConnectionError(ValueError, RuntimeError):
    """Raised when an unencrypted IMAP connection to a remote host is refused."""


def _is_loopback_host(host: str) -> bool:
    """Return True for localhost and loopback IP literals (e.g. Proton Bridge)."""
    normalized = (host or "").strip().strip("[]").rstrip(".").lower()
    if not normalized:
        return False
    if normalized == "localhost":
        return True
    try:
        address = ipaddress.ip_address(normalized.split("%", 1)[0])
    except ValueError:
        return False
    if address.is_loopback:
        return True
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped.is_loopback
    return False


def _validate_plaintext_connection(cfg: IMAPConfig) -> None:
    """Refuse cleartext IMAP login to remote hosts unless explicitly overridden."""
    if cfg.use_ssl or _is_loopback_host(cfg.host):
        return
    override = (os.environ.get("MAILSHIFT_ALLOW_PLAINTEXT") or "").strip().lower()
    if override in {"1", "true", "yes"}:
        return
    raise _PlaintextConnectionError(
        f"Refusing plaintext IMAP login to non-loopback host '{cfg.host}': "
        "credentials would be sent unencrypted/cleartext. Enable SSL/TLS or set "
        "MAILSHIFT_ALLOW_PLAINTEXT=1 to explicitly allow this."
    )


def _connect(cfg: IMAPConfig, timeout: int = 30) -> IMAPConnection:
    """Open an IMAP connection with an explicit socket timeout."""
    _validate_plaintext_connection(cfg)
    conn = (
        imaplib.IMAP4_SSL(cfg.host, cfg.port, ssl_context=ssl.create_default_context(), timeout=timeout)
        if cfg.use_ssl
        else imaplib.IMAP4(cfg.host, cfg.port, timeout=timeout)
    )
    try:
        try:
            conn.login(cfg.username, cfg.password.get_secret_value())
        except Exception:
            # An authentication response can contain the LOGIN arguments.
            raise RuntimeError(t("engine.login_failed")) from None
        # A server may advertise UIDPLUS or MOVE only after authentication.
        status, data = conn.capability()
        conn.capabilities = ()
        if status == "OK" and data and isinstance(data[-1], bytes):
            conn.capabilities = tuple(data[-1].decode("ascii", errors="replace").upper().split())
    except Exception:
        try:
            conn.shutdown()
        except Exception:
            pass
        raise
    return conn


def _has_capability(conn: IMAPConnection, name: str) -> bool:
    return name in conn.capabilities or name.encode("ascii") in conn.capabilities


def _supports_uid_expunge(conn: IMAPConnection) -> bool:
    return _has_capability(conn, "UIDPLUS") or _has_capability(conn, "IMAP4REV2")


def _extract_uidvalidity(conn) -> Optional[str]:
    def _parse(value) -> Optional[str]:
        if isinstance(value, (list, tuple)):
            for item in reversed(value):
                parsed = _parse(item)
                if parsed:
                    return parsed
            return None
        if isinstance(value, (bytes, bytearray)):
            text = value.decode("ascii", errors="replace").strip()
        elif isinstance(value, (str, int)):
            text = str(value).strip()
        else:
            return None
        return text or None

    try:
        untagged = getattr(conn, "untagged_responses", None)
        if isinstance(untagged, dict) and "UIDVALIDITY" in untagged:
            parsed = _parse(untagged.get("UIDVALIDITY"))
            if parsed:
                return parsed
        response = conn.response("UIDVALIDITY")
        if isinstance(response, tuple) and len(response) >= 2:
            parsed = _parse(response[1])
            if parsed:
                return parsed
        attr = getattr(conn, "uidvalidity", None)
        if isinstance(attr, (bytes, bytearray, str, int)):
            return _parse(attr)
    except Exception:
        pass
    return None


def _decode_bytes(data: bytes, charset: str | None = None) -> str:
    encoding = charset or "utf-8"
    try:
        return data.decode(encoding, errors="replace")
    except (LookupError, TypeError):
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("latin-1", errors="replace")


def _decode_header_value(raw: str | bytes | None) -> str:
    if not raw:
        return ""
    raw = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    try:
        parts = email.header.decode_header(raw)
    except Exception:
        return raw
    return " ".join(
        _decode_bytes(p, c) if isinstance(p, bytes) else str(p)
        for p, c in parts
    )


def _extract_unsubscribe_url(msg: Message) -> str:
    """Extract the first HTTP(S) URL from the List-Unsubscribe header."""
    raw = msg.get("List-Unsubscribe", "")
    if not raw:
        return ""
    match = _UNSUB_URL_RE.search(raw)
    return match.group(1) if match else ""


def _has_attachment(msg: Message) -> bool:
    parts = list(msg.walk()) if msg.is_multipart() else [msg]
    for part in parts:
        if "attachment" in str(part.get("Content-Disposition", "") or "").lower():
            return True
        filename = part.get_filename()
        if filename and str(filename).strip():
            return True
    # Header-only FETCH cannot inspect child MIME part headers, so treat
    # attachment-capable multipart containers conservatively.
    if not msg.is_multipart():
        ctype = msg.get_content_type().lower()
        if ctype in (
            "multipart/mixed",
            "multipart/related",
            "multipart/report",
            "multipart/signed",
            "multipart/encrypted",
        ):
            return True
    return False


def _extract_body_preview(msg: Message, max_chars: int = 500) -> str:
    text_body, html_body = "", ""
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if "attachment" in str(part.get("Content-Disposition", "")).lower():
            continue
        ct = part.get_content_type()
        if ct in ("text/plain", "text/html") and (
            payload := part.get_payload(decode=True)
        ):
            decoded = _decode_bytes(payload, part.get_content_charset())
            if ct == "text/plain" and not text_body:
                text_body = decoded
            elif ct == "text/html" and not html_body:
                html_body = decoded

    # HTML Parsing Optimizasyonu: CPU darboğazını önlemek için lxml kullanıyoruz
    try:
        final_text = text_body or BeautifulSoup(
            html_body, "lxml"
        ).get_text(separator=" ", strip=True)
    except Exception:
        # lxml kurulu değilse veya patlarsa varsayılan html.parser'a düş
        final_text = text_body or BeautifulSoup(
            html_body, "html.parser"
        ).get_text(separator=" ", strip=True)
        
    return final_text[:max_chars]


# ---------------------------------------------------------------------------
# Retry helper
# ---------------------------------------------------------------------------

class _ActionAbortError(RuntimeError):
    """Raised when an operation must stop immediately for safety."""


def _with_retry(
    fn: Callable,
    rl: RateLimitConfig,
    label: str = "",
    on_error: Optional[Callable[[Exception, int], None]] = None,
):
    """Call *fn()* up to *rl.max_retries* times with exponential back-off."""
    delay = rl.retry_backoff
    last_exc: Exception | None = None
    for attempt in range(1, rl.max_retries + 1):
        try:
            return fn()
        except _ActionAbortError:
            raise
        except Exception as exc:
            last_exc = exc
            if on_error:
                try:
                    on_error(exc, attempt)
                except _ActionAbortError:
                    raise
                except Exception as hook_exc:
                    log.warning(
                        f"Retry hook failed for '{label}' on attempt {attempt}: "
                        f"{hook_exc}"
                    )
            if attempt < rl.max_retries:
                log.warning(
                    f"Retry {attempt}/{rl.max_retries} for '{label}' "
                    f"after {delay:.1f}s | {exc}"
                )
                time.sleep(delay)
                delay *= 2  # exponential back-off
            else:
                log.error(
                    f"All {rl.max_retries} retries exhausted for '{label}': {exc}"
                )
    raise last_exc  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Bulk IMAP fetch
# ---------------------------------------------------------------------------

def _fetch_mails_bulk(
    conn: IMAPConnection,
    uids: list[str],
    fetch_body: bool = False,
    max_body_chars: int = 500,
) -> list[MailMeta]:
    """Fetch a single pre-sized chunk of UIDs; raises on IMAP error."""
    if not uids:
        return []
    uid_str = ",".join(uids)
    query = "(RFC822.SIZE BODY.PEEK[])" if fetch_body else "(RFC822.SIZE BODY.PEEK[HEADER])"

    status, data = conn.uid("fetch", uid_str, query)
    if status != "OK" or not data:
        raise RuntimeError(f"FETCH returned status={status}")

    results: list[MailMeta] = []
    for item in data:
        if not isinstance(item, tuple):
            continue
        try:
            msg_info = item[0].decode(errors="replace")
            uid_match = _UID_RE.search(msg_info)
            parsed_uid = uid_match.group(1) if uid_match else None

            size_match = _SIZE_RE.search(msg_info)
            size_bytes = int(size_match.group(1)) if size_match else 0

            msg = email.message_from_bytes(item[1])

            if parsed_uid:
                results.append(
                    MailMeta(
                        uid=parsed_uid,
                        subject=_decode_header_value(msg.get("Subject")),
                        sender=_decode_header_value(msg.get("From")),
                        date=_decode_header_value(msg.get("Date")),
                        size_bytes=size_bytes,
                        body_preview=(
                            _extract_body_preview(msg, max_body_chars)
                            if fetch_body
                            else ""
                        ),
                        has_attachment=_has_attachment(msg),
                        unsubscribe_url=_extract_unsubscribe_url(msg),
                    )
                )
        except Exception:
            continue
    return results


# ---------------------------------------------------------------------------
# MailEngine
# ---------------------------------------------------------------------------

class MailEngine:
    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self._rl: RateLimitConfig = cfg.rate_limit
        self._conn: Optional[IMAPConnection] = None
        self.action_cancel_reason: Optional[str] = None
        self._uidvalidity: Optional[str] = None

    @property
    def cache_endpoint(self) -> str:
        imap = self.cfg.imap
        scheme = "imaps" if imap.use_ssl else "imap"
        return f"{scheme}://[{imap.host}]:{imap.port}"

    def _activate_cache_scope(self) -> None:
        from ..db.database import set_active_cache_scope
        set_active_cache_scope(
            self.cfg.imap.username,
            self.cache_endpoint,
            "INBOX",
            self._uidvalidity,
        )

    def _ensure_uidvalidity(self) -> None:
        if self._conn is not None and self._uidvalidity is None:
            self._uidvalidity = _extract_uidvalidity(self._conn)
        self._activate_cache_scope()

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    def connect(self) -> None:
        log.info(
            f"Connecting to IMAP server at "
            f"{self.cfg.imap.host}:{self.cfg.imap.port} "
            f"(timeout={self._rl.connect_timeout}s)"
        )
        self._conn = _connect(self.cfg.imap, timeout=self._rl.connect_timeout)
        try:
            status, _ = self._conn.select("INBOX")
            if status != "OK":
                raise RuntimeError(f"INBOX SELECT returned {status}")
            self._uidvalidity = _extract_uidvalidity(self._conn)
            self._activate_cache_scope()
        except Exception:
            self.disconnect()
            raise
        log.info("IMAP connection established and INBOX selected")

    def disconnect(self) -> None:
        if self._conn:
            log.info("Disconnecting from IMAP server")
            try:
                self._conn.logout()
            except Exception as e:
                log.warning(f"Error disconnecting: {e}")
            self._conn = None
        try:
            from ..db.database import set_active_cache_scope
            set_active_cache_scope(None)
        except Exception:
            pass

    def _is_connection_error(self, exc: Exception) -> bool:
        if isinstance(exc, (imaplib.IMAP4.abort, ssl.SSLError, socket.timeout, OSError)):
            return True
        msg = str(exc).lower()
        return any(
            token in msg
            for token in (
                "eof",
                "socket",
                "connection",
                "broken pipe",
                "timed out",
                "connection reset",
                "imap",
            )
        )

    def _recover_connection(self, exc: Exception, label: str, attempt: int) -> None:
        if not self._is_connection_error(exc):
            return
        self._force_reconnect(label, attempt)

    def _force_reconnect(self, label: str, attempt: int) -> None:
        log.warning(f"Forcing IMAP reconnect during '{label}' (attempt {attempt})")
        old_conn = self._conn
        self._conn = None

        if old_conn:
            try:
                old_conn.logout()
            except Exception:
                pass

        old_uidvalidity = self._uidvalidity
        new_conn = _connect(self.cfg.imap, timeout=self._rl.connect_timeout)
        try:
            select_result = new_conn.select("INBOX")
            if (
                isinstance(select_result, tuple)
                and select_result
                and select_result[0] != "OK"
            ):
                raise RuntimeError(f"INBOX SELECT returned {select_result[0]}")
        except Exception:
            try:
                new_conn.logout()
            except Exception:
                pass
            self._conn = None
            raise
        self._conn = new_conn
        new_uidvalidity = _extract_uidvalidity(new_conn)
        if (
            old_uidvalidity is None
            or new_uidvalidity is None
            or old_uidvalidity != new_uidvalidity
        ):
            message = t("engine.uidvalidity_changed")
            self.action_cancel_reason = message
            log.error(
                f"UIDVALIDITY could not be verified after reconnect "
                f"({old_uidvalidity} -> {new_uidvalidity}); aborting action"
            )
            raise _ActionAbortError(message)
        self._uidvalidity = new_uidvalidity
        self._activate_cache_scope()
        log.info("IMAP reconnect successful; INBOX re-selected")

    def _revalidate_uidvalidity(self, label: str) -> None:
        """Re-SELECT INBOX and verify UIDVALIDITY right before mutating mail."""
        if self._conn is None or self._uidvalidity is None:
            message = t("engine.uidvalidity_changed")
            self.action_cancel_reason = message
            raise _ActionAbortError(message)
        try:
            select_result = self._conn.select("INBOX")
        except _ActionAbortError:
            raise
        except Exception as exc:
            message = t("engine.uidvalidity_changed")
            self.action_cancel_reason = message
            log.error(
                f"Cannot re-select INBOX to verify UIDVALIDITY before {label}: "
                f"{exc}; aborting action"
            )
            raise _ActionAbortError(message) from exc
        status = (
            select_result[0]
            if isinstance(select_result, tuple) and select_result
            else select_result
        )
        current = _extract_uidvalidity(self._conn) if status == "OK" else None
        if status != "OK" or current is None or current != self._uidvalidity:
            message = t("engine.uidvalidity_changed")
            self.action_cancel_reason = message
            log.error(
                f"UIDVALIDITY could not be verified before {label} "
                f"(expected={self._uidvalidity}, got={current}, "
                f"select={status}); aborting action"
            )
            raise _ActionAbortError(message)
        log.debug(f"UIDVALIDITY verified before {label}: {current}")

    def __enter__(self) -> MailEngine:
        self.connect()
        return self

    def __exit__(self, *_) -> None:
        self.disconnect()

    # ------------------------------------------------------------------
    # UID listing
    # ------------------------------------------------------------------

    def _build_search_criteria(self) -> list[str]:
        criteria = ["ALL"]
        if self.cfg.since:
            criteria.extend(["SINCE", self.cfg.since])
        if self.cfg.before:
            criteria.extend(["BEFORE", self.cfg.before])
        return criteria

    def list_uids(self) -> list[str]:
        assert self._conn, "Not connected"
        self._ensure_uidvalidity()
        search_criteria = self._build_search_criteria()
        log.info(f"Searching messages in INBOX with criteria: {' '.join(search_criteria)}")
        status, data = self._conn.uid("search", None, *search_criteria)
        if status != "OK" or not data or not data[0]:
            log.warning("No messages found or search failed")
            return []
        uids = data[0].decode().split()[::-1]
        log.info(f"Found {len(uids)} total messages in INBOX")
        return uids[: self.cfg.scan_limit] if self.cfg.scan_limit else uids

    # ------------------------------------------------------------------
    # Header / body fetching — rate-limit + retry + checkpoint
    # ------------------------------------------------------------------

    def fetch_headers_concurrent(
        self,
        uids: list[str],
        progress_cb: Optional[Callable[[MailMeta], None]] = None,
        resume: bool = False,
    ) -> list[MailMeta]:
        assert self._conn, "Not connected"
        from ..db.database import mark_uids_fetched, get_fetched_uids, save_mails_cache

        self._ensure_uidvalidity()
        rl = self._rl

        if resume:
            done = get_fetched_uids(
                self.cfg.imap.username,
                self.cache_endpoint,
                "INBOX",
                uidvalidity=self._uidvalidity,
            )
            pending = [u for u in uids if u not in done]
            log.info(
                f"Resume mode: {len(done)} already fetched, "
                f"{len(pending)} remaining"
            )
        else:
            pending = uids

        results: list[MailMeta] = []
        chunks = list(chunk_list(pending, rl.fetch_chunk_size))
        total_chunks = len(chunks)
        chunk_delay = max(0.0, rl.chunk_delay)

        log.info(
            f"Fetching headers for {len(pending)} messages "
            f"in {total_chunks} chunks of {rl.fetch_chunk_size}"
        )

        for chunk_idx, chunk in enumerate(chunks, start=1):
            chunk_started = time.perf_counter()
            had_retry = False

            def _fetch(c=chunk):
                return _fetch_mails_bulk(
                    self._conn,
                    c,
                    fetch_body=False, 
                    max_body_chars=self.cfg.ollama.max_body_chars,
                )

            def _on_fetch_error(exc: Exception, attempt: int, lbl: str) -> None:
                nonlocal had_retry
                had_retry = True
                self._recover_connection(exc, lbl, attempt)

            try:
                chunk_results = _with_retry(
                    _fetch, rl, label=f"fetch chunk {chunk_idx}/{total_chunks}",
                    on_error=lambda exc, attempt, lbl=(
                        f"fetch chunk {chunk_idx}/{total_chunks}"
                    ): _on_fetch_error(exc, attempt, lbl),
                )
            except _ActionAbortError:
                raise
            except Exception as exc:
                log.error(f"Chunk {chunk_idx}/{total_chunks} failed permanently: {exc}")
                chunk_results = []

            # Dinamik Fetch Optimizasyonu: Küçük boyutlu maillerin body'sini hemen çek
            small_uids = [
                m.uid for m in chunk_results 
                if 0 < m.size_bytes <= SMALL_MAIL_THRESHOLD_BYTES
            ]
            if small_uids:
                try:
                    small_bodies = _fetch_mails_bulk(
                        self._conn, small_uids, fetch_body=True,
                        max_body_chars=self.cfg.ollama.max_body_chars
                    )
                    body_map = {m.uid: m for m in small_bodies}
                    for meta in chunk_results:
                        full_meta = body_map.get(meta.uid)
                        if full_meta is not None:
                            meta.body_preview = full_meta.body_preview
                            meta.has_attachment = meta.has_attachment or full_meta.has_attachment
                except Exception as e:
                    log.warning(f"Failed dynamic body fetch for chunk {chunk_idx}: {e}")

            chunk_elapsed = time.perf_counter() - chunk_started

            for meta in chunk_results:
                results.append(meta)
                if progress_cb:
                    progress_cb(meta)

            if chunk_results:
                mark_uids_fetched(
                    [m.uid for m in chunk_results],
                    self.cfg.imap.username,
                    self.cache_endpoint,
                    "INBOX",
                    uidvalidity=self._uidvalidity,
                )
                save_mails_cache(
                    chunk_results,
                    batch_size=rl.db_batch_size,
                    username=self.cfg.imap.username,
                    host=self.cache_endpoint,
                    mailbox="INBOX",
                    uidvalidity=self._uidvalidity,
                )

            if had_retry:
                base = max(chunk_delay, rl.chunk_delay)
                chunk_delay = min(0.5, (base * 1.5) + 0.01)
            elif chunk_elapsed < 0.4 and chunk_delay > 0:
                chunk_delay = max(0.0, (chunk_delay * 0.85) - 0.005)

            if chunk_idx < total_chunks and chunk_delay > 0:
                time.sleep(chunk_delay)

        log.info(f"Successfully fetched {len(results)} message headers")
        return results

    def fetch_body_for_cached_mails(
        self,
        mails: list[MailMeta],
        progress_cb: Optional[Callable[[MailMeta], None]] = None,
    ) -> list[MailMeta]:
        assert self._conn, "Not connected"
        from ..db.database import save_mails_cache

        self._ensure_uidvalidity()
        rl = self._rl
        # Zaten body_preview'ı dolu olanları elediğimizden emin oluyoruz
        uids = [m.uid for m in mails if not m.body_preview]
        if not uids:
            return mails
            
        fetched_dict: dict[str, MailMeta] = {}
        chunks = list(chunk_list(uids, rl.fetch_chunk_size))
        total_chunks = len(chunks)

        log.info(
            f"Fetching bodies for {len(uids)} cached messages "
            f"in {total_chunks} chunks"
        )

        for chunk_idx, chunk in enumerate(chunks, start=1):
            def _fetch(c=chunk):
                return _fetch_mails_bulk(
                    self._conn,
                    c,
                    fetch_body=True,
                    max_body_chars=self.cfg.ollama.max_body_chars,
                )

            try:
                chunk_results = _with_retry(
                    _fetch, rl, label=f"body chunk {chunk_idx}/{total_chunks}",
                    on_error=lambda exc, attempt, lbl=(
                        f"body chunk {chunk_idx}/{total_chunks}"
                    ): self._recover_connection(exc, lbl, attempt),
                )
            except _ActionAbortError:
                raise
            except Exception as exc:
                log.error(f"Body chunk {chunk_idx}/{total_chunks} failed permanently: {exc}")
                chunk_results = []

            for meta in chunk_results:
                fetched_dict[meta.uid] = meta

            if chunk_idx < total_chunks and rl.chunk_delay > 0:
                time.sleep(rl.chunk_delay)

        for mail in mails:
            full_meta = fetched_dict.get(mail.uid)
            if full_meta is not None:
                mail.body_preview = full_meta.body_preview
                mail.has_attachment = mail.has_attachment or full_meta.has_attachment
            if progress_cb:
                progress_cb(mail)

        save_mails_cache(
            mails,
            batch_size=rl.db_batch_size,
            username=self.cfg.imap.username,
            host=self.cache_endpoint,
            mailbox="INBOX",
            uidvalidity=self._uidvalidity,
        )
        return mails

    # ------------------------------------------------------------------
    # Analysis
    # ------------------------------------------------------------------

    def analyze(
        self,
        mails: list[MailMeta],
        progress_cb: Optional[Callable[[ScanResult], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> tuple[list[ScanResult], ScanStats]:
        from .analyzers.fast import fast_analyze, extract_fast_category
        from .analyzers.pro import pro_analyze
        from ..utils.hardware import calculate_optimal_workers

        stats = ScanStats()
        stats_lock = Lock()
        need_llm = self.cfg.mode == Mode.PRO

        # ── Phase 1: Fast heuristic scan ──
        fast_results: list[ScanResult] = []
        for meta in mails:
            if cancel_event and cancel_event.is_set():
                break
            res = fast_analyze(meta)
            fast_results.append(res)
        
        if not need_llm or (cancel_event and cancel_event.is_set()):
            for res in fast_results:
                self._record_stats(stats, stats_lock, res, progress_cb)
            return fast_results, stats

        # ── Phase 2: Batch fetch bodies only for SIL candidates ──
        sil_candidates = [r for r in fast_results if r.decision == "SIL"]
        tut_results = [r for r in fast_results if r.decision == "TUT"]
        
        need_body_mails = [r.mail for r in sil_candidates if not r.mail.body_preview]
        if need_body_mails:
            log.info(f"analyze(): Fetching bodies for {len(need_body_mails)} candidates")
            self.fetch_body_for_cached_mails(need_body_mails)

        # ── Phase 3: Parallel LLM verification ──
        max_workers = calculate_optimal_workers(
            self.cfg.ollama.model,
            self.cfg.mode.value,
            manual_workers=self.cfg.max_workers,
            backend=self.cfg.llm_backend
        )
        
        llm_results: list[ScanResult | None] = [None] * len(sil_candidates)

        def _llm_worker(idx: int, candidate: ScanResult) -> tuple[int, ScanResult]:
            if cancel_event and cancel_event.is_set():
                return idx, ScanResult(mail=candidate.mail, decision="TUT", reason="cancelled")
            
            llm_cfg = self.cfg.lm_studio if self.cfg.llm_backend == "lm_studio" else self.cfg.ollama
            # Timeout mekanizması pro_analyze içinde HTTP client seviyesinde ele alınmalıdır.
            res = pro_analyze(
                candidate.mail, 
                llm_cfg, 
                backend=self.cfg.llm_backend, 
                fast_reason=candidate.reason,
                fast_category=extract_fast_category(candidate.reason),
                cancel_event=cancel_event
            )
            return idx, res

        # Model takılmalarını engellemek için agresif timeout takibi
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_idx = {
                executor.submit(_llm_worker, i, c): i 
                for i, c in enumerate(sil_candidates)
            }
            # Eğer local model (VRAM dolması vs.) yanıt vermezse worker kilitlenmesini önle
            timeout_limit = 60.0 
            
            for future in as_completed(future_to_idx):
                idx = future_to_idx[future]
                try:
                    # Timeout limitini burada da uyguluyoruz
                    _, res = future.result(timeout=timeout_limit)
                    llm_results[idx] = res
                except TimeoutError:
                    log.error(f"LLM worker timeout ({timeout_limit}s) for candidate {idx}")
                    llm_results[idx] = ScanResult(
                        mail=sil_candidates[idx].mail, 
                        decision="TUT", 
                        reason="analyze-timeout"
                    )
                except Exception as exc:
                    log.warning(f"LLM worker failed for candidate {idx}: {exc}")
                    llm_results[idx] = ScanResult(
                        mail=sil_candidates[idx].mail, 
                        decision="TUT", 
                        reason=f"analyze-error:{exc}"
                    )

        final_results = tut_results + [r for r in llm_results if r is not None]
        for res in final_results:
            self._record_stats(stats, stats_lock, res, progress_cb)

        return final_results, stats

    def _record_stats(self, stats: ScanStats, lock: Lock, res: ScanResult, cb: Optional[Callable]) -> None:
        with lock:
            stats.total_scanned += 1
            stats.total_size_bytes += res.mail.size_bytes
            if res.decision == "SIL":
                stats.marked_for_deletion += 1
                stats.marked_size_bytes += res.mail.size_bytes
        if cb:
            cb(res)

    # ------------------------------------------------------------------
    # Deletion / trash
    # ------------------------------------------------------------------

    def _guarded_expunge(self, uids: list[str]) -> bool:
        if not uids:
            return True
        self._revalidate_uidvalidity("expunge")
        if not _supports_uid_expunge(self._conn):
            message = t("engine.uid_expunge_required")
            self.action_cancel_reason = message
            raise _ActionAbortError(message)
        status, _ = self._conn.uid("expunge", ",".join(uids))
        if status != "OK":
            raise RuntimeError(f"UID EXPUNGE returned {status}")
        return True

    def _clear_deleted_flags(self, uids: list[str], label: str) -> bool:
        """Remove only the \\Deleted flag we added to *uids* after a failed action."""
        if not uids:
            return True
        uid_str = ",".join(uids)

        def _unflag():
            self._revalidate_uidvalidity(label)
            status, _ = self._conn.uid("store", uid_str, "-FLAGS", r"(\Deleted)")
            if status != "OK":
                raise RuntimeError(f"STORE -FLAGS returned {status}")

        try:
            _with_retry(
                _unflag,
                self._rl,
                label=label,
                on_error=lambda exc, attempt, lbl=label: self._recover_connection(
                    exc, lbl, attempt
                ),
            )
            log.info(f"Cleared temporary \\Deleted flags for {len(uids)} messages")
            return True
        except Exception as exc:
            message = t("engine.flags_cleanup_failed")
            if self.action_cancel_reason:
                self.action_cancel_reason = f"{self.action_cancel_reason} {message}"
            else:
                self.action_cancel_reason = message
            log.error(
                f"Could not clear \\Deleted flags for UIDs {uid_str} after "
                f"cancellation: {exc}. {message}"
            )
            return False

    def delete_mails(
        self,
        uids: list[str],
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> list[str]:
        assert self._conn, "Not connected"
        self.action_cancel_reason = None
        self._ensure_uidvalidity()
        rl = self._rl
        deleted: list[str] = []
        chunks = list(chunk_list(uids, rl.delete_chunk_size))
        total_chunks = len(chunks)
        log.info(f"Deleting {len(uids)} messages in {total_chunks} chunks")

        if not uids:
            return []
        if not _supports_uid_expunge(self._conn):
            self.action_cancel_reason = t("engine.uid_expunge_required")
            return []

        for chunk_idx, chunk in enumerate(chunks, start=1):
            uid_str = ",".join(chunk)
            try:
                self._revalidate_uidvalidity(
                    f"delete chunk {chunk_idx}/{total_chunks}"
                )
            except _ActionAbortError as exc:
                log.error(f"Delete chunk {chunk_idx}/{total_chunks} aborted: {exc}")
                break

            def _store(u=uid_str):
                status, _ = self._conn.uid("store", u, "+FLAGS", r"(\Deleted)")
                if status != "OK":
                    raise RuntimeError(f"STORE returned {status}")

            try:
                _with_retry(
                    _store,
                    rl,
                    label=f"delete chunk {chunk_idx}/{total_chunks}",
                    on_error=lambda exc, attempt, lbl=(
                        f"delete chunk {chunk_idx}/{total_chunks}"
                    ): self._recover_connection(exc, lbl, attempt),
                )
                deleted.extend(chunk)
                if progress_cb:
                    for uid in chunk:
                        progress_cb(uid)
            except _ActionAbortError as e:
                log.error(f"Delete chunk {chunk_idx}/{total_chunks} aborted: {e}")
                break
            except Exception as e:
                log.error(f"Delete chunk {chunk_idx}/{total_chunks} failed: {e}")

            if chunk_idx < total_chunks and rl.chunk_delay > 0:
                time.sleep(rl.chunk_delay)

        if self.action_cancel_reason:
            self._clear_deleted_flags(deleted, "delete flag cleanup")
            return []
        if not deleted:
            return []

        log.info("Expunging deleted messages")
        try:
            _with_retry(
                lambda: self._guarded_expunge(deleted),
                rl,
                label="delete expunge",
                on_error=lambda exc, attempt: self._recover_connection(
                    exc, "delete expunge", attempt
                ),
            )
        except _ActionAbortError as exc:
            log.error(f"Delete expunge aborted: {exc}")
            self._clear_deleted_flags(deleted, "delete flag cleanup")
            return []
        except Exception as exc:
            log.error(f"Delete expunge failed after retries: {exc}")
            self._clear_deleted_flags(deleted, "delete flag cleanup")
            return []

        log.info(f"Deleted {len(deleted)} messages successfully")
        return deleted

    def _resolve_trash_folders(self, hint: str) -> list[str]:
        assert self._conn, "Not connected"
        candidates: list[str] = []
        if hint:
            candidates.append(hint.strip('"'))

        lines: list | None = None
        for attempt in range(1, self._rl.max_retries + 1):
            try:
                status, listed_lines = self._conn.list('""', "*")
                if status == "OK":
                    lines = listed_lines
                else:
                    log.warning(f"Trash folder LIST returned status={status}")
                break
            except _ActionAbortError:
                raise
            except Exception as e:
                if self._is_connection_error(e) and attempt < self._rl.max_retries:
                    self._force_reconnect("trash folder discovery", attempt)
                    continue
                log.warning(f"Trash folder discovery failed: {e}")
                break

        flagged_candidates: list[str] = []
        named_candidates: list[str] = []
        if lines:
            for line in lines:
                if not line:
                    continue
                text = (
                    line.decode(errors="replace") if isinstance(line, bytes) else str(line)
                )
                m = re.search(r'"([^"]+)"\s*$|(\S+)\s*$', text)
                if not m:
                    continue
                name = (m.group(1) or m.group(2)).strip('"')
                lower_text = text.lower()
                has_trash_flag = r"\trash" in lower_text
                if has_trash_flag:
                    flagged_candidates.append(name)
                elif _folder_matches_trash_name(name):
                    named_candidates.append(name)
        candidates.extend(flagged_candidates)
        candidates.extend(named_candidates)

        if self.cfg.provider == Provider.GMAIL:
            candidates.extend([
                "[Gmail]/Trash", "[Google Mail]/Trash", "[Gmail]/Bin",
                "[Google Mail]/Bin", "Trash",
            ])

        deduped: list[str] = []
        seen: set[str] = set()
        for folder in candidates:
            clean_folder = folder.strip().strip('"')
            if not clean_folder:
                continue
            key = clean_folder.casefold()
            if key in seen:
                continue
            seen.add(key)
            deduped.append(clean_folder)

        if not deduped:
            deduped = ["Trash"]

        if len(deduped) == 1 and deduped[0] == hint.strip('"'):
            log.warning(f"No trash folder found via LIST; falling back to: {deduped[0]}")
        else:
            log.debug(f"Trash folder candidates: {deduped}")

        return deduped

    def _move_with_uid_move(
        self,
        uids: list[str],
        trash_folder: str,
        progress_cb: Optional[Callable[[str], None]],
    ) -> list[str]:
        """Trash selected UIDs on servers offering MOVE without UID EXPUNGE."""
        moved: list[str] = []
        try:
            folders = self._resolve_trash_folders(trash_folder)
            for chunk in chunk_list(uids, self._rl.delete_chunk_size):
                self._revalidate_uidvalidity("UID MOVE")
                for folder in folders:
                    quoted = '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'
                    status, _ = self._conn.uid("move", ",".join(chunk), quoted)
                    if status == "OK":
                        moved.extend(chunk)
                        if progress_cb:
                            for uid in chunk:
                                progress_cb(uid)
                        break
                else:
                    raise RuntimeError("No trash folder accepted UID MOVE")
        except _ActionAbortError as exc:
            log.error(f"UID MOVE aborted: {exc}")
        except Exception as exc:
            # A lost response can follow a successful move. Do not replay it.
            log.error(f"UID MOVE did not complete: {exc}")
        return moved

    def move_to_trash(
        self,
        uids: list[str],
        trash_folder: str = "Trash",
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> list[str]:
        assert self._conn, "Not connected"
        self.action_cancel_reason = None
        self._ensure_uidvalidity()
        if not uids:
            return []
        if not _supports_uid_expunge(self._conn):
            if _has_capability(self._conn, "MOVE"):
                return self._move_with_uid_move(uids, trash_folder, progress_cb)
            self.action_cancel_reason = t("engine.uid_move_required")
            return []
        rl = self._rl
        try:
            folders = self._resolve_trash_folders(trash_folder)
        except _ActionAbortError as e:
            log.error(f"Trash folder discovery aborted: {e}")
            return []
        moved: list[str] = []
        chunks = list(chunk_list(uids, rl.delete_chunk_size))
        total_chunks = len(chunks)
        log.info(
            f"Moving {len(uids)} messages to trash folders {folders} "
            f"in {total_chunks} chunks"
        )
        for chunk_idx, chunk in enumerate(chunks, start=1):
            uid_str = ",".join(chunk)
            chunk_folders = list(folders)
            copy_attempted = False
            try:
                self._revalidate_uidvalidity(
                    f"trash chunk {chunk_idx}/{total_chunks}"
                )
            except _ActionAbortError as exc:
                log.error(f"Trash chunk {chunk_idx}/{total_chunks} aborted: {exc}")
                break

            # --- HATA DÜZELTİLDİ: Copy ve Store işlemleri ayrıldı ---
            def _copy(u=uid_str):
                nonlocal copy_attempted
                if copy_attempted:
                    raise RuntimeError("COPY outcome is uncertain after connection loss; retry cancelled")
                last_status = "NO"
                for folder in chunk_folders:
                    copy_attempted = True
                    status, _ = self._conn.uid("copy", u, f'"{folder}"')
                    if status == "OK":
                        return  # Başarılı kopyalama, Store işi diğer adıma bırakıldı.
                    copy_attempted = False
                    last_status = status
                    log.debug(f"COPY returned {status} for trash folder '{folder}', trying next candidate")
                raise RuntimeError(f"COPY returned {last_status}")

            def _on_copy_error(exc: Exception, attempt: int, lbl: str) -> None:
                nonlocal folders, chunk_folders
                self._recover_connection(exc, lbl, attempt)
                refreshed_folders = self._resolve_trash_folders(trash_folder)
                if refreshed_folders != folders:
                    log.info(f"Refreshed trash folder candidates: {refreshed_folders}")
                folders = refreshed_folders
                chunk_folders = list(refreshed_folders)

            def _store_deleted(u=uid_str):
                store_status, _ = self._conn.uid("store", u, "+FLAGS", r"(\Deleted)")
                if store_status != "OK":
                    raise RuntimeError(f"STORE returned {store_status}")

            try:
                # 1. Aşama: Güvenli Kopyalama
                _with_retry(
                    _copy, rl, label=f"trash chunk copy {chunk_idx}/{total_chunks}",
                    on_error=lambda exc, attempt, lbl=(
                        f"trash chunk copy {chunk_idx}/{total_chunks}"
                    ): _on_copy_error(exc, attempt, lbl),
                )
                
                # 2. Aşama: Etiketleme (Eğer koparsa kopyalama baştan yapılmaz, sadece bu denenir)
                try:
                    self._revalidate_uidvalidity(
                        f"trash chunk store {chunk_idx}/{total_chunks}"
                    )
                except _ActionAbortError as exc:
                    log.error(
                        f"Trash chunk {chunk_idx}/{total_chunks} aborted: {exc}"
                    )
                    break
                _with_retry(
                    _store_deleted, rl, label=f"trash chunk store {chunk_idx}/{total_chunks}",
                    on_error=lambda exc, attempt, lbl=(
                        f"trash chunk store {chunk_idx}/{total_chunks}"
                    ): self._recover_connection(exc, lbl, attempt),
                )
                
                moved.extend(chunk)
                if progress_cb:
                    for uid in chunk:
                        progress_cb(uid)
            except _ActionAbortError as e:
                log.error(f"Trash chunk {chunk_idx}/{total_chunks} aborted: {e}")
                break
            except Exception as e:
                log.error(f"Trash chunk {chunk_idx}/{total_chunks} failed: {e}")

            if chunk_idx < total_chunks and rl.chunk_delay > 0:
                time.sleep(rl.chunk_delay)

        if self.action_cancel_reason:
            self._clear_deleted_flags(moved, "trash flag cleanup")
            return []
        if not moved:
            return []
        try:
            _with_retry(
                lambda: self._guarded_expunge(moved), rl, label="trash expunge",
                on_error=lambda exc, attempt: self._recover_connection(exc, "trash expunge", attempt),
            )
        except _ActionAbortError as exc:
            log.error(f"Trash expunge aborted: {exc}")
            self._clear_deleted_flags(moved, "trash flag cleanup")
            return []
        except Exception as exc:
            log.error(f"Trash expunge failed after retries: {exc}")
            self._clear_deleted_flags(moved, "trash flag cleanup")
            return []

        log.info(f"Moved {len(moved)} messages to trash successfully")
        return moved

    # ------------------------------------------------------------------
    # High-level convenience entry-point
    # ------------------------------------------------------------------

    def run(
        self,
        fetch_progress_cb: Optional[Callable] = None,
        analyze_progress_cb: Optional[Callable] = None,
        delete_progress_cb: Optional[Callable] = None,
        resume: bool = False,
    ) -> tuple[list[ScanResult], ScanStats]:
        log.info("Starting Engine run")
        try:
            self.connect()
            uids = self.list_uids()
            if not uids:
                from ..db.database import clear_checkpoint
                clear_checkpoint(self.cfg.imap.username, self.cache_endpoint, "INBOX")
                log.info("No messages found.")
                return [], ScanStats()

            mails = self.fetch_headers_concurrent(
                uids, progress_cb=fetch_progress_cb, resume=resume
            )
            results, stats = self.analyze(mails, progress_cb=analyze_progress_cb)
            from ..db.database import clear_checkpoint
            clear_checkpoint(self.cfg.imap.username, self.cache_endpoint, "INBOX")

            if not self.cfg.dry_run and (
                delete_uids := [r.mail.uid for r in results if r.decision == "SIL"]
            ):
                self.delete_mails(delete_uids, progress_cb=delete_progress_cb)

            return results, stats
        finally:
            self.disconnect()
