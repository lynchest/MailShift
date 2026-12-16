import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Optional, Iterator, List, Set, Dict
from contextlib import contextmanager

from ..models.models import MailMeta
from ..utils.paths import get_path

DB_FILE = get_path("mailshift.db")
_DB_INITIALIZED = False
_ACTIVE_CACHE_SCOPE: Optional[tuple[str, str]] = None


def _normalize_uidvalidity(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        return value.decode("ascii", errors="replace").strip()
    if isinstance(value, (str, int)):
        return str(value).strip()
    return ""


def set_active_cache_scope(
    username: Optional[str],
    host: str = "",
    mailbox: str = "INBOX",
    uidvalidity=None,
) -> None:
    """Bind unscoped cache calls to one account/mailbox/UIDVALIDITY."""
    global _ACTIVE_CACHE_SCOPE
    if not username:
        _ACTIVE_CACHE_SCOPE = None
        return
    _ACTIVE_CACHE_SCOPE = (
        _checkpoint_scope(username, host, mailbox),
        _normalize_uidvalidity(uidvalidity),
    )


def _resolve_cache_scope(
    scope_key: Optional[str] = None,
    username: Optional[str] = None,
    host: Optional[str] = None,
    mailbox: str = "INBOX",
    uidvalidity=None,
) -> tuple[str, str]:
    if username is not None:
        return (
            _checkpoint_scope(username, host or "", mailbox),
            _normalize_uidvalidity(uidvalidity),
        )
    if scope_key is not None:
        active_uv = (
            _ACTIVE_CACHE_SCOPE[1]
            if _ACTIVE_CACHE_SCOPE is not None and _ACTIVE_CACHE_SCOPE[0] == scope_key
            else ""
        )
        return (
            scope_key,
            active_uv if uidvalidity is None else _normalize_uidvalidity(uidvalidity),
        )
    if _ACTIVE_CACHE_SCOPE is not None:
        active_key, active_uv = _ACTIVE_CACHE_SCOPE
        return (
            active_key,
            active_uv if uidvalidity is None else _normalize_uidvalidity(uidvalidity),
        )
    return "default", _normalize_uidvalidity(uidvalidity)

@contextmanager
def get_db_connection() -> Iterator[sqlite3.Connection]:
    """Provide a transactional scope around a series of operations."""
    # Timeout 15.0 saniye yapıldı: Çoklu thread okuma/yazmalarında "database is locked" engellenir
    conn = sqlite3.connect(DB_FILE, timeout=15.0)
    try:
        # Performans: WAL (Write-Ahead Logging) ve Memory tabanlı geçici depolama
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        
        with conn:  # Hata olmazsa otomatik commit, hata olursa rollback yapar
            yield conn
    finally:
        conn.close()

def init_db() -> None:
    """Initialize the SQLite database with required tables."""
    global _DB_INITIALIZED
    if _DB_INITIALIZED and DB_FILE.exists():
        return

    with get_db_connection() as conn:
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS mails_cache (
                scope_key TEXT NOT NULL DEFAULT 'default',
                uidvalidity TEXT NOT NULL DEFAULT '',
                uid TEXT NOT NULL,
                subject TEXT,
                sender TEXT,
                date TEXT,
                size_bytes INTEGER,
                body_preview TEXT,
                has_attachment INTEGER,
                unsubscribe_url TEXT DEFAULT '',
                PRIMARY KEY (scope_key, uidvalidity, uid)
            );

            -- Checkpoint table: tracks fetched UIDs per account/mailbox/UIDVALIDITY scope
            CREATE TABLE IF NOT EXISTS fetch_checkpoint (
                scope_key TEXT NOT NULL,
                uidvalidity TEXT NOT NULL DEFAULT '',
                uid TEXT NOT NULL,
                PRIMARY KEY (scope_key, uidvalidity, uid)
            );
        ''')
        existing = {row[1] for row in conn.execute("PRAGMA table_info(mails_cache)").fetchall()}
        if "scope_key" not in existing:
            unsubscribe_col = "unsubscribe_url" if "unsubscribe_url" in existing else "''"
            conn.execute("ALTER TABLE mails_cache RENAME TO mails_cache_legacy")
            conn.execute("""
                CREATE TABLE mails_cache (
                    scope_key TEXT NOT NULL DEFAULT 'default',
                    uidvalidity TEXT NOT NULL DEFAULT '',
                    uid TEXT NOT NULL,
                    subject TEXT,
                    sender TEXT,
                    date TEXT,
                    size_bytes INTEGER,
                    body_preview TEXT,
                    has_attachment INTEGER,
                    unsubscribe_url TEXT DEFAULT '',
                    PRIMARY KEY (scope_key, uidvalidity, uid)
                )
            """)
            conn.execute(f"""
                INSERT INTO mails_cache
                (scope_key, uidvalidity, uid, subject, sender, date, size_bytes, body_preview, has_attachment, unsubscribe_url)
                SELECT 'legacy', '', uid, subject, sender, date, size_bytes, body_preview, has_attachment, {unsubscribe_col}
                FROM mails_cache_legacy
            """)
            conn.execute("DROP TABLE mails_cache_legacy")

        existing = {row[1] for row in conn.execute("PRAGMA table_info(mails_cache)").fetchall()}
        if "unsubscribe_url" not in existing:
            conn.execute("ALTER TABLE mails_cache ADD COLUMN unsubscribe_url TEXT DEFAULT ''")

        checkpoint_columns = {row[1] for row in conn.execute("PRAGMA table_info(fetch_checkpoint)").fetchall()}
        if "scope_key" not in checkpoint_columns:
            conn.execute("ALTER TABLE fetch_checkpoint RENAME TO fetch_checkpoint_legacy")
            conn.execute("""
                CREATE TABLE fetch_checkpoint (
                    scope_key TEXT NOT NULL,
                    uidvalidity TEXT NOT NULL DEFAULT '',
                    uid TEXT NOT NULL,
                    PRIMARY KEY (scope_key, uidvalidity, uid)
                )
            """)
            conn.execute("""
                INSERT INTO fetch_checkpoint (scope_key, uidvalidity, uid)
                SELECT 'legacy', '', uid FROM fetch_checkpoint_legacy
            """)
            conn.execute("DROP TABLE fetch_checkpoint_legacy")
        elif "uidvalidity" not in checkpoint_columns:
            conn.execute("ALTER TABLE fetch_checkpoint RENAME TO fetch_checkpoint_legacy")
            conn.execute("""
                CREATE TABLE fetch_checkpoint (
                    scope_key TEXT NOT NULL,
                    uidvalidity TEXT NOT NULL DEFAULT '',
                    uid TEXT NOT NULL,
                    PRIMARY KEY (scope_key, uidvalidity, uid)
                )
            """)
            conn.execute("""
                INSERT INTO fetch_checkpoint (scope_key, uidvalidity, uid)
                SELECT scope_key, '', uid FROM fetch_checkpoint_legacy
            """)
            conn.execute("DROP TABLE fetch_checkpoint_legacy")
    _DB_INITIALIZED = True

# ---------------------------------------------------------------------------
# Cache helpers
# ---------------------------------------------------------------------------

def save_mails_cache(
    mails: List[MailMeta],
    batch_size: int = 500,
    scope_key: Optional[str] = None,
    username: Optional[str] = None,
    host: Optional[str] = None,
    mailbox: str = "INBOX",
    uidvalidity=None,
) -> None:
    """Persist a list of MailMeta objects to the SQLite cache."""
    if not mails:
        return

    init_db()
    resolved_scope, resolved_uidvalidity = _resolve_cache_scope(
        scope_key, username, host, mailbox, uidvalidity
    )
    rows = [
        (
            resolved_scope,
            resolved_uidvalidity,
            m.uid,
            m.subject,
            m.sender,
            m.date,
            m.size_bytes,
            m.body_preview,
            1 if m.has_attachment else 0,
            m.unsubscribe_url,
        )
        for m in mails
    ]

    with get_db_connection() as conn:
        for i in range(0, len(rows), batch_size):
            conn.executemany(
                '''
                INSERT OR REPLACE INTO mails_cache
                (scope_key, uidvalidity, uid, subject, sender, date, size_bytes, body_preview, has_attachment, unsubscribe_url)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                rows[i : i + batch_size],
            )

def load_mails_cache(
    scope_key: Optional[str] = None,
    username: Optional[str] = None,
    host: Optional[str] = None,
    mailbox: str = "INBOX",
    uidvalidity=None,
) -> Optional[List[MailMeta]]:
    """Load cached MailMeta objects from SQLite for the active scope."""
    if not DB_FILE.exists():
        return None

    init_db()
    resolved_scope, resolved_uidvalidity = _resolve_cache_scope(
        scope_key, username, host, mailbox, uidvalidity
    )
    try:
        with get_db_connection() as conn:
            cursor = conn.execute(
                '''
                SELECT uid, subject, sender, date, size_bytes, body_preview, has_attachment, unsubscribe_url
                FROM mails_cache
                WHERE scope_key = ? AND uidvalidity = ?
                ''',
                (resolved_scope, resolved_uidvalidity),
            )
            rows = cursor.fetchall()

            if not rows:
                return None

            return [
                MailMeta(
                    uid=r[0], subject=r[1], sender=r[2], date=r[3],
                    size_bytes=r[4], body_preview=r[5], has_attachment=bool(r[6]),
                    unsubscribe_url=r[7] or "",
                ) for r in rows
            ]
    except sqlite3.Error:
        return None

def load_mails_cache_by_uids(
    uids: List[str],
    batch_size: int = 500,
    scope_key: Optional[str] = None,
    username: Optional[str] = None,
    host: Optional[str] = None,
    mailbox: str = "INBOX",
    uidvalidity=None,
) -> List[MailMeta]:
    """Load only cached MailMeta rows for the provided UID list."""
    if not uids or not DB_FILE.exists():
        return []

    init_db()
    resolved_scope, resolved_uidvalidity = _resolve_cache_scope(
        scope_key, username, host, mailbox, uidvalidity
    )
    rows_by_uid: Dict[str, MailMeta] = {}

    try:
        with get_db_connection() as conn:
            # UIDs chunking to respect SQLite variable limits (usually 999)
            for i in range(0, len(uids), batch_size):
                chunk = uids[i : i + batch_size]
                placeholders = ",".join("?" for _ in chunk)

                cursor = conn.execute(
                    f"""
                    SELECT uid, subject, sender, date, size_bytes, body_preview, has_attachment, unsubscribe_url
                    FROM mails_cache
                    WHERE scope_key = ? AND uidvalidity = ? AND uid IN ({placeholders})
                    """,
                    [resolved_scope, resolved_uidvalidity, *chunk],
                )

                for r in cursor.fetchall():
                    rows_by_uid[r[0]] = MailMeta(
                        uid=r[0], subject=r[1], sender=r[2], date=r[3],
                        size_bytes=r[4], body_preview=r[5], has_attachment=bool(r[6]),
                        unsubscribe_url=r[7] or "",
                    )
    except sqlite3.Error:
        return []

    # Orijinal UID sırasını koruyarak döndür
    return [rows_by_uid[uid] for uid in uids if uid in rows_by_uid]

def clear_mails_cache() -> None:
    """Clear cached mail data by removing the SQLite file for a fully fresh scan."""
    global _DB_INITIALIZED
    if not DB_FILE.exists():
        return

    try:
        DB_FILE.unlink()
        _DB_INITIALIZED = False
        return
    except OSError:
        # Fallback for transient file locks: best-effort cache cleanup.
        init_db()
        with get_db_connection() as conn:
            conn.execute("DELETE FROM mails_cache")

# ---------------------------------------------------------------------------
# Checkpoint helpers
# ---------------------------------------------------------------------------

def _checkpoint_scope(username: str, host: str, mailbox: str) -> str:
    scope = json.dumps([username, host.casefold(), mailbox.casefold()], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(scope.encode("utf-8")).hexdigest()


def mark_uids_fetched(
    uids: List[str],
    username: str,
    host: str,
    mailbox: str = "INBOX",
    uidvalidity=None,
) -> None:
    """Record that *uids* have been successfully fetched in the current run."""
    if not uids:
        return

    init_db()
    scope = _checkpoint_scope(username, host, mailbox)
    uv = _normalize_uidvalidity(uidvalidity)
    with get_db_connection() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO fetch_checkpoint (scope_key, uidvalidity, uid) VALUES (?, ?, ?)",
            [(scope, uv, u) for u in uids],
        )

def get_fetched_uids(
    username: str,
    host: str,
    mailbox: str = "INBOX",
    uidvalidity=None,
) -> Set[str]:
    """Return the set of UIDs already checkpointed (fetched) in this run."""
    if not DB_FILE.exists():
        return set()

    init_db()
    scope = _checkpoint_scope(username, host, mailbox)
    uv = _normalize_uidvalidity(uidvalidity)
    try:
        with get_db_connection() as conn:
            cursor = conn.execute(
                "SELECT uid FROM fetch_checkpoint WHERE scope_key = ? AND uidvalidity = ?",
                (scope, uv),
            )
            return {row[0] for row in cursor.fetchall()}
    except sqlite3.Error:
        return set()

def clear_checkpoint(
    username: str,
    host: str,
    mailbox: str = "INBOX",
    uidvalidity=None,
) -> None:
    """Clear checkpoint rows for one account and mailbox (all UIDVALIDITY variants when omitted)."""
    if not DB_FILE.exists():
        return

    init_db()
    scope = _checkpoint_scope(username, host, mailbox)
    with get_db_connection() as conn:
        if uidvalidity is None:
            conn.execute(
                "DELETE FROM fetch_checkpoint WHERE scope_key = ?",
                (scope,),
            )
        else:
            conn.execute(
                "DELETE FROM fetch_checkpoint WHERE scope_key = ? AND uidvalidity = ?",
                (scope, _normalize_uidvalidity(uidvalidity)),
            )
