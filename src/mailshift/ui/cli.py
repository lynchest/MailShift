import getpass
import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
import threading
from pathlib import Path
from typing import Optional

# Üst düzey importlar
import keyring
import requests
import psutil

from rich import box
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.prompt import Confirm, Prompt
from rich.table import Table

# --- Proje İçi İçe Aktarmalar ---
from ..i18n import t
from ..core.analyzers.pro import unload_ollama_model
from ..core.analyzers.decision import (
    DEFAULT_MODEL_ID as DECISION_MODEL_ID,
    DEFAULT_MODEL_LICENSE,
    DEFAULT_MODEL_SIZE_LABEL,
    decision_dependencies_available,
    is_model_cached,
)
from ..config.config import (
    Mode,
    Provider,
    PROVIDER_LABELS,
    PROVIDER_DEFAULTS,
    add_to_blacklist,
    add_to_whitelist,
    list_keywords,
    remove_from_blacklist,
    remove_from_whitelist,
)
from .styles import console, clear_console
from ..utils.paths import get_path, PACKAGE_DIR, ROOT_DIR
from ..utils.logger import log


# --- Sabitler ---
_EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$")
_KEYRING_SERVICE = "MailShift"

OLLAMA_BASE_URL = "http://localhost:11434"
LM_STUDIO_BASE_URL = "http://localhost:1234"
REQ_TIMEOUT_QUICK = 3
REQ_TIMEOUT_DEFAULT = 5
REQ_TIMEOUT_LONG = 30
POLL_INTERVAL = 2.0


# --- Durum Yönetimi ---
class LLMState:
    """LLM servislerinin bu oturumda başlatılıp başlatılmadığını takip eder."""
    def __init__(self):
        self.ollama_started_by_us = False
        self.used_saved_credentials = False
        self.lm_studio_started_by_us = False

session_state = LLMState()


# --- Yardımcı Fonksiyonlar ---

def _kill_process_by_name(process_name: str) -> bool:
    """İşletim sisteminden bağımsız (psutil) olarak süreçleri isme göre sonlandırır."""
    killed_any = False
    for proc in psutil.process_iter(['name']):
        try:
            if proc.info['name'] and process_name.lower() in proc.info['name'].lower():
                proc.kill()
                killed_any = True
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return killed_any

def preload_model_in_background(model_name: str, backend: str) -> None:
    """Seçilen modeli arkaplanda asenkron olarak VRAM'e yükler (Warm-up)."""
    def _warmup():
        if backend == "ollama":
            try:
                requests.post(
                    f"{OLLAMA_BASE_URL}/api/generate",
                    json={"model": model_name, "keep_alive": "30m"},
                    timeout=120
                )
            except Exception as e:
                log.error(f"Warmup error (ollama): {e}")
        elif backend == "lm_studio":
            try:
                requests.post(
                    f"{LM_STUDIO_BASE_URL}/v1/chat/completions",
                    json={
                        "model": model_name,
                        "messages": [{"role": "user", "content": "warmup"}],
                        "max_tokens": 1
                    },
                    timeout=120
                )
            except Exception as e:
                log.error(f"Warmup error (lm_studio): {e}")

    console.print(t("cli.model.preload", model=model_name))
    thread = threading.Thread(target=_warmup, daemon=True)
    thread.start()


# --- Kimlik Yönetimi ---

def _load_saved_credentials() -> dict[str, dict[str, str]]:
    return {}

def _default_credential_endpoint(provider: Provider) -> tuple[str, int, bool]:
    defaults = PROVIDER_DEFAULTS[provider]
    return defaults["host"], defaults["port"], defaults["use_ssl"]


def _get_saved_credentials(
    provider: Provider, endpoint: tuple[str, int, bool] | None = None,
) -> tuple[str, str] | None:
    default_endpoint = _default_credential_endpoint(provider)
    endpoint = endpoint or default_endpoint
    try:
        saved = keyring.get_password(_KEYRING_SERVICE, f"{provider.value}:credentials")
        if saved:
            record = json.loads(saved)
            if isinstance(record, dict) and record.get("endpoint") == list(endpoint):
                username, password = record.get("username"), record.get("password")
                if isinstance(username, str) and isinstance(password, str) and username and password:
                    return username, password
            return None
        if provider != Provider.CUSTOM and endpoint == default_endpoint:
            username = keyring.get_password(_KEYRING_SERVICE, f"{provider.value}:username")
            password = keyring.get_password(_KEYRING_SERVICE, f"{provider.value}:password")
            if username and password:
                return username, password
    except json.JSONDecodeError:
        pass
    except keyring.errors.KeyringError:
        console.print(t("cli.keyring.read_error", error=t("cli.keyring.unavailable")))
    return None


def _save_credentials(
    provider: Provider, username: str, password: str, endpoint: tuple[str, int, bool] | None = None,
) -> bool:
    endpoint = endpoint or _default_credential_endpoint(provider)
    if not endpoint[0]:
        return False
    record = json.dumps({"endpoint": endpoint, "username": username, "password": password})
    try:
        keyring.set_password(_KEYRING_SERVICE, f"{provider.value}:credentials", record)
        return True
    except keyring.errors.KeyringError:
        console.print(t("cli.keyring.write_error", error=t("cli.keyring.unavailable")))
        return False


# --- Girdi İstekleri ---

def _is_valid_email(value: str) -> bool:
    return bool(_EMAIL_RE.match(value.strip()))

def _prompt_email(label: str) -> str:
    while True:
        value = Prompt.ask(f"\n[bold cyan]{label}[/bold cyan]").strip()
        if _is_valid_email(value):
            clear_console()
            return value
        console.print(t("cli.email.invalid", value=value))


def _prompt_nonempty(label: str) -> str:
    while True:
        value = Prompt.ask(f"\n[bold cyan]{label}[/bold cyan]").strip()
        if value:
            clear_console()
            return value
        console.print(t("cli.creds.username_empty"))

def prompt_provider() -> Provider:
    providers = [
        Provider.GMAIL,
        Provider.PROTON,
        Provider.ICLOUD,
        Provider.YAHOO,
        Provider.FASTMAIL,
        Provider.ZOHO,
        Provider.GMX,
        Provider.MAILCOM,
        Provider.CUSTOM,
    ]
    table = Table(box=None, show_header=False, padding=(0, 2))
    table.add_column(style="bold yellow", width=4)
    table.add_column(style="bold", width=12)
    table.add_column(style="dim")
    for index, provider in enumerate(providers, start=1):
        table.add_row(
            f"[{index}]",
            PROVIDER_LABELS[provider],
            t(f"cli.provider.{provider.value}"),
        )
    console.print(Panel(table, title=t("cli.provider.title"), border_style="cyan", box=box.ROUNDED))
    choice = Prompt.ask(
        t("cli.provider.prompt"),
        choices=[str(i) for i in range(1, len(providers) + 1)],
        default="1",
    )
    clear_console()
    return providers[int(choice) - 1]

_PROVIDER_DOMAINS = {
    "gmail.com": Provider.GMAIL, "googlemail.com": Provider.GMAIL,
    "proton.me": Provider.PROTON, "protonmail.com": Provider.PROTON, "pm.me": Provider.PROTON,
    "icloud.com": Provider.ICLOUD, "me.com": Provider.ICLOUD, "mac.com": Provider.ICLOUD,
    "yahoo.com": Provider.YAHOO, "yahoo.com.tr": Provider.YAHOO, "ymail.com": Provider.YAHOO,
    "fastmail.com": Provider.FASTMAIL, "fastmail.fm": Provider.FASTMAIL,
    "zoho.com": Provider.ZOHO, "zohomail.com": Provider.ZOHO,
    "gmx.com": Provider.GMX, "gmx.net": Provider.GMX, "gmx.de": Provider.GMX,
    "mail.com": Provider.MAILCOM,
}
_LAST_ACCOUNT_FILE = "last_account.json"


def detect_provider(address: str) -> Optional[Provider]:
    """Return the provider for a well-known e-mail domain, else None."""
    return _PROVIDER_DOMAINS.get(address.strip().rpartition("@")[2].lower())


def load_last_account() -> Optional[tuple[Provider, str]]:
    """Return the last account that logged in and still has a saved password."""
    try:
        with open(get_path(_LAST_ACCOUNT_FILE), encoding="utf-8") as handle:
            record = json.load(handle)
        provider, username = Provider(record["provider"]), record["username"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if provider == Provider.CUSTOM:
        return None
    saved = _get_saved_credentials(provider)
    if not saved or saved[0] != username:
        return None
    return provider, username


def remember_account(provider: Provider, username: str) -> None:
    try:
        with open(get_path(_LAST_ACCOUNT_FILE), "w", encoding="utf-8") as handle:
            json.dump({"provider": provider.value, "username": username}, handle)
    except OSError as exc:
        log.warning(f"Could not remember the last account: {exc}")


def forget_account(provider: Provider) -> None:
    """Drop a saved password the server rejected, so the next run asks again."""
    try:
        keyring.delete_password(_KEYRING_SERVICE, f"{provider.value}:credentials")
    except keyring.errors.KeyringError:
        pass
    try:
        os.remove(get_path(_LAST_ACCOUNT_FILE))
    except OSError:
        pass


def resolve_account(username: Optional[str] = None) -> tuple[Provider, str]:
    """Find provider and address, asking only for what cannot be worked out."""
    if not username:
        last = load_last_account()
        if last:
            console.print(t("cli.account.using_last", username=last[1]))
            return last
        username = _prompt_nonempty(t("cli.account.email_label"))
    username = username.strip()
    return detect_provider(username) or prompt_provider(), username


def auto_select_mode() -> tuple[Mode, str, str, Optional[int]]:
    """Pick the best local AI that is ready to use, without asking."""
    if decision_dependencies_available():
        return Mode.PRO, DECISION_MODEL_ID, "decision", None
    lm_models = [m for m in get_lm_studio_models(timeout=2) if "embed" not in m.lower()]
    if lm_models:
        model = next((m for m in lm_models if "qwen3.5" in m.lower()), lm_models[0])
        preload_model_in_background(model, "lm_studio")
        return Mode.PRO, model, "lm_studio", None
    ollama_models = {m.lower(): m for m in get_ollama_models(timeout=2)}
    for wanted in ("qwen3.5:2b", "qwen3.5:4b", "qwen3.5:0.8b"):
        if wanted in ollama_models:
            preload_model_in_background(ollama_models[wanted], "ollama")
            return Mode.PRO, ollama_models[wanted], "ollama", None
    console.print(t("cli.auto.fast"))
    return Mode.FAST, "qwen3.5:2B", "ollama", None


def prompt_custom_imap_settings() -> tuple[str, int, bool]:
    while True:
        host = Prompt.ask(t("cli.custom_imap.host_prompt")).strip()
        if host:
            break
        console.print(t("cli.custom_imap.host_empty"))

    while True:
        raw_port = Prompt.ask("[bold cyan]IMAP Port[/bold cyan]", default="993").strip()
        if raw_port.isdigit() and 1 <= int(raw_port) <= 65535:
            port = int(raw_port)
            break
        console.print(t("cli.custom_imap.invalid_port", port=raw_port))

    use_ssl = Prompt.ask(t("cli.custom_imap.ssl_prompt"), choices=["y", "n"], default="y")
    clear_console()
    return host, port, use_ssl.lower() == "y"


# --- LM Studio İşlemleri ---

def check_lm_studio_installed() -> bool:
    if shutil.which("lms") is not None:
        return True
    if sys.platform != "win32" or shutil.which("winget") is None:
        return False
    try:
        result = subprocess.run(
            ["winget", "list", "--id", "ElementLabs.LMStudio", "-e"],
            capture_output=True, text=True, timeout=REQ_TIMEOUT_LONG,
        )
        return "ElementLabs.LMStudio" in (result.stdout + result.stderr)
    except (subprocess.SubprocessError, OSError):
        return False

def open_lm_studio_download_page() -> bool:
    try:
        return webbrowser.open("https://lmstudio.ai", new=2)
    except Exception:
        return False

def install_lm_studio() -> bool:
    if sys.platform == "win32":
        if shutil.which("winget") is None:
            console.print(t("cli.lmstudio.winget_missing"))
            return False
        command = [
            "winget", "install", "--id", "ElementLabs.LMStudio", "-e",
            "--accept-package-agreements", "--accept-source-agreements",
        ]
        title = t("cli.lmstudio.installing_winget")
    elif sys.platform == "darwin":
        if shutil.which("brew") is None:
            console.print(t("cli.homebrew_missing_lmstudio"))
            return False
        command = ["brew", "install", "--cask", "lm-studio"]
        title = t("cli.lmstudio.installing_brew")
    else:
        console.print(t("cli.lmstudio.auto_unsupported"))
        console.print(t("cli.lmstudio.manual_install"))
        return False

    console.print(f"\n[bold yellow]{title}[/bold yellow]")
    try:
        process = subprocess.Popen(command, stdout=sys.stdout, stderr=sys.stderr)
        process.wait()

        if process.returncode == 0:
            console.print(t("cli.lmstudio.installed"))
            return True
        console.print(t("cli.lmstudio.install_failed", code=process.returncode))
        return False
    except OSError as exc:
        console.print(t("cli.launch_failed", error=exc))
        return False

def _is_lm_studio_server_running(base_url: str = LM_STUDIO_BASE_URL) -> bool:
    try:
        resp = requests.get(f"{base_url}/v1/models", timeout=REQ_TIMEOUT_QUICK)
        return resp.status_code == 200
    except requests.RequestException:
        return False

def start_lm_studio_server(base_url: str = LM_STUDIO_BASE_URL, max_retries: int = 5, retry_delay: int = 2) -> bool:
    if _is_lm_studio_server_running(base_url=base_url):
        return True
    if shutil.which("lms") is None:
        return False

    console.print(t("cli.lmstudio.server_starting"))
    try:
        kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            kwargs.update({"creationflags": 0x08000000, "close_fds": True, "stdin": subprocess.DEVNULL})
        else:
            kwargs.update({"start_new_session": True})
            
        subprocess.Popen(["lms", "server", "start"], **kwargs)
    except OSError:
        return False

    for _ in range(max_retries):
        time.sleep(retry_delay)
        if _is_lm_studio_server_running(base_url=base_url):
            session_state.lm_studio_started_by_us = True
            console.print(t("cli.lmstudio.server_started"))
            return True
    return False

def cleanup_lm_studio_if_it_was_started_by_us() -> None:
    if not session_state.lm_studio_started_by_us or shutil.which("lms") is None:
        return
    console.print(t("cli.lmstudio.server_stopping"))
    try:
        subprocess.run(["lms", "server", "stop"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
    except (subprocess.SubprocessError, OSError):
        pass

def get_lm_studio_models(base_url: str = LM_STUDIO_BASE_URL, timeout: int = REQ_TIMEOUT_DEFAULT) -> list[str]:
    try:
        resp = requests.get(f"{base_url}/v1/models", timeout=timeout)
        resp.raise_for_status()
        return [m["id"] for m in resp.json().get("data", [])]
    except requests.RequestException:
        return []

def _extract_lm_studio_status_payload(payload: object, model_name: str) -> dict:
    if isinstance(payload, dict):
        downloads = payload.get("downloads")
        if isinstance(downloads, list) and downloads:
            target_model = model_name.lower()
            for item in downloads:
                if not isinstance(item, dict):
                    continue
                item_model = str(item.get("model") or item.get("model_id") or item.get("id") or "")
                if item_model.lower() == target_model:
                    return item
            first = downloads[0]
            if isinstance(first, dict):
                return first
        status_obj = payload.get("download")
        if isinstance(status_obj, dict):
            return status_obj
        return payload
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        return payload[0]
    return {}

def _parse_lm_studio_download_status(payload: object, model_name: str) -> tuple[str, float, bool, bool, str]:
    item = _extract_lm_studio_status_payload(payload, model_name)
    status_raw = str(item.get("status") or item.get("state") or item.get("phase") or "").strip()
    message = str(item.get("message") or item.get("detail") or "").strip()
    error = str(item.get("error") or "").strip()
    progress_raw = item.get("progress")
    percent = 0.0
    if isinstance(progress_raw, (int, float)):
        percent = float(progress_raw)
        if percent <= 1.0:
            percent *= 100.0
    elif isinstance(progress_raw, str):
        clean = progress_raw.replace("%", "").strip()
        try:
            percent = float(clean)
            if percent <= 1.0:
                percent *= 100.0
        except ValueError:
            percent = 0.0
    total = item.get("total")
    completed = item.get("completed")
    if percent <= 0 and isinstance(total, (int, float)) and isinstance(completed, (int, float)) and total:
        percent = (float(completed) / float(total)) * 100.0
    status_lower = status_raw.lower()
    is_done = status_lower in {"completed", "complete", "success", "succeeded", "finished", "ready", "downloaded"}
    is_failed = status_lower in {"failed", "error", "cancelled", "canceled"}
    if is_done:
        percent = max(percent, 100.0)
    percent = min(max(percent, 0.0), 100.0)
    status_text = status_raw or message or t("cli.download.default_status")
    error_message = error or (message if is_failed else "")
    return status_text, percent, is_done, is_failed, error_message

def download_lm_studio_model(model_name: str, base_url: str = LM_STUDIO_BASE_URL, timeout_seconds: int = 1800) -> bool:
    model_name = model_name.strip()
    if not model_name:
        return False
    console.print(t("cli.lmstudio.downloading_header", model=model_name))
    try:
        start_resp = requests.post(
            f"{base_url}/api/v1/models/download",
            json={"source": "huggingface", "model": model_name},
            timeout=REQ_TIMEOUT_LONG,
        )
        start_resp.raise_for_status()
    except requests.RequestException as exc:
        console.print(t("cli.lmstudio.download_start_failed", error=exc))
        return False
    
    started_at = time.time()
    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), BarColumn(), TaskProgressColumn(), TimeElapsedColumn(), console=console, transient=True) as progress:
        task = progress.add_task(t("cli.download.progress", model=model_name), total=100)
        while True:
            if time.time() - started_at > timeout_seconds:
                console.print(t("cli.lmstudio.download_timeout", model=model_name))
                return False
            try:
                status_resp = requests.get(f"{base_url}/api/v1/models/download/status", timeout=10)
                status_resp.raise_for_status()
                status_payload = status_resp.json()
            except requests.RequestException:
                progress.update(task, description=t("cli.download.status_fetching"))
                time.sleep(POLL_INTERVAL)
                continue
                
            status_text, percent, is_done, is_failed, error_message = _parse_lm_studio_download_status(status_payload, model_name)
            progress.update(task, completed=percent, description=status_text)
            
            if is_done:
                progress.update(task, completed=100)
                console.print(t("cli.download.completed", model=model_name))
                return True
            if is_failed:
                console.print(t("cli.download.error", error=error_message or t("cli.download.unknown_error")))
                return False
            time.sleep(POLL_INTERVAL)

def ensure_lm_studio_model(model_name: str, available_models: list[str] | None = None, base_url: str = LM_STUDIO_BASE_URL, max_attempts: int = 2) -> bool:
    current = available_models if available_models is not None else get_lm_studio_models(base_url=base_url)
    target_model = model_name.lower()
    if any(target_model == m.lower() for m in current):
        return True
    for attempt in range(1, max_attempts + 1):
        console.print(t("cli.lmstudio.model_missing", model=model_name, attempt=attempt, attempts=max_attempts))
        if download_lm_studio_model(model_name, base_url=base_url):
            refreshed = get_lm_studio_models(base_url=base_url, timeout=8)
            if any(target_model == m.lower() for m in refreshed):
                return True
    return False


# --- Ollama İşlemleri ---

def check_ollama_installed() -> bool:
    return shutil.which("ollama") is not None

def show_ollama_next_steps(reason: str = "") -> None:
    steps = t("cli.ollama.steps")
    extra = f"[yellow]{reason}[/yellow]\n\n" if reason else ""
    console.print(Panel(
        t("cli.ollama.next_steps_panel", extra=extra, steps=steps),
        title=t("cli.ollama.next_steps_title"),
        border_style="yellow",
        box=box.ROUNDED,
    ))

def install_ollama() -> bool:
    if sys.platform == "win32":
        command = ["powershell", "-Command", "irm https://ollama.com/install.ps1 | iex"]
        title = t("cli.ollama.installing_title")
    elif sys.platform == "darwin":
        if shutil.which("brew") is None:
            console.print(t("cli.homebrew_missing_ollama"))
            return False
        command = ["brew", "install", "ollama"]
        title = t("cli.ollama.installing_brew_title")
    else:
        console.print(t("cli.ollama.auto_unsupported"))
        console.print(t("cli.ollama.manual_install"))
        return False

    console.print(f"\n[bold yellow]{title}[/bold yellow]")
    try:
        process = subprocess.Popen(command, stdout=sys.stdout, stderr=sys.stderr)
        process.wait()
        if process.returncode == 0:
            console.print(t("cli.ollama.install_command_ran"))
            return True
        return False
    except OSError as e:
        console.print(t("cli.ollama.launch_failed", error=e))
        return False

def _launch_ollama_process() -> bool:
    try:
        kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            kwargs.update({"creationflags": 0x08000000, "close_fds": True, "stdin": subprocess.DEVNULL})
        else:
            kwargs.update({"start_new_session": True})
            
        subprocess.Popen(["ollama", "serve"], **kwargs)
        return True
    except OSError:
        return False

def stop_ollama() -> bool:
    killed = _kill_process_by_name("ollama")
    if sys.platform == "win32":
        _kill_process_by_name("ollama_llama_server")
    time.sleep(2)
    return killed

def cleanup_ollama_if_it_was_started_by_us(model_name: Optional[str] = None):
    if session_state.ollama_started_by_us:
        console.print(t("cli.ollama.auto_started_stopping"))
        stop_ollama()
    elif model_name:
        console.print(t("cli.ollama.unloading_model", model=model_name))
        unload_ollama_model(model=model_name)

def _is_ollama_running() -> bool:
    try:
        resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=REQ_TIMEOUT_QUICK)
        return resp.status_code == 200
    except requests.RequestException:
        return False

def start_ollama(max_retries: int = 3, retry_delay: int = 3) -> bool:
    console.print(t("cli.ollama.starting"))
    if not check_ollama_installed() or not _launch_ollama_process():
        return False

    for _ in range(max_retries):
        time.sleep(retry_delay)
        if get_ollama_models():
            console.print(t("cli.ollama.started"))
            session_state.ollama_started_by_us = True
            return True
    return False

def get_ollama_models(base_url: str = OLLAMA_BASE_URL, timeout: int = REQ_TIMEOUT_DEFAULT) -> list[str]:
    try:
        resp = requests.get(f"{base_url}/api/tags", timeout=timeout)
        resp.raise_for_status()
        return [m["name"] for m in resp.json().get("models", [])]
    except requests.RequestException:
        return []

def download_ollama_model(model_name: str, base_url: str = OLLAMA_BASE_URL) -> bool:
    console.print(t("cli.ollama.downloading_header", model=model_name))
    try:
        with requests.post(f"{base_url}/api/pull", json={"name": model_name}, stream=True) as resp:
            resp.raise_for_status()
            with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), BarColumn(), TaskProgressColumn(), TimeElapsedColumn(), console=console, transient=True) as progress:
                task = progress.add_task(t("cli.download.progress", model=model_name), total=100)
                for line in resp.iter_lines():
                    if line:
                        data = json.loads(line.decode("utf-8"))
                        status = data.get("status", "")
                        if "total" in data and "completed" in data and data["total"] > 0:
                            percent = (data["completed"] / data["total"]) * 100
                            progress.update(task, completed=percent, description=f"{status} ({data['completed']/1024/1024:.1f}MB / {data['total']/1024/1024:.1f}MB)")
                        else:
                            progress.update(task, description=status)
                            
                        if status == "success":
                            progress.update(task, completed=100)
                            break
        console.print(t("cli.download.completed", model=model_name))
        return True
    except requests.RequestException as e:
        console.print(t("cli.ollama.download_failed", error=e))
        return False

def ensure_ollama_model(model_name: str, available_models: list[str] | None = None, base_url: str = OLLAMA_BASE_URL, max_attempts: int = 2) -> bool:
    current = available_models if available_models is not None else get_ollama_models(base_url=base_url)
    target_model = model_name.lower()
    if any(target_model == m.lower() for m in current):
        return True
    for attempt in range(1, max_attempts + 1):
        if download_ollama_model(model_name, base_url=base_url):
            refreshed = get_ollama_models(base_url=base_url, timeout=8)
            if any(target_model == m.lower() for m in refreshed):
                return True
    return False


# --- Prompts ve Akış Yönetimi ---

def prompt_llm_backend() -> str:
    available = decision_dependencies_available()
    table = Table(box=None, show_header=False, padding=(0, 2))
    table.add_column(style="bold yellow", width=4)
    table.add_column(style="bold", width=26)
    table.add_column(style="dim")
    recommended = f"[bold green]{t('cli.llm.recommended')}[/bold green]"
    if available:
        table.add_row("[1]", t("cli.llm.decision"), recommended)
        table.add_row("[2]", "LM Studio", t("cli.llm.lmstudio.desc"))
        table.add_row("[3]", "Ollama", t("cli.llm.ollama.desc"))
        choices = ["1", "2", "3"]
        default = "1"
        mapping = {"1": "decision", "2": "lm_studio", "3": "ollama"}
    else:
        table.add_row("[1]", "LM Studio", t("cli.llm.lmstudio.desc"))
        table.add_row("[2]", "Ollama", recommended)
        table.add_row("[3]", t("cli.llm.decision"), f"[dim]{t('cli.llm.decision.not_installed')}[/dim]")
        choices = ["1", "2", "3"]
        default = "2"
        mapping = {"1": "lm_studio", "2": "ollama", "3": "decision"}
    console.print(Panel(
        table,
        title=t("cli.llm.title"),
        border_style="cyan",
        box=box.ROUNDED,
    ))
    if not available:
        console.print(Panel(
            t("cli.llm.decision.install_hint"),
            title=t("cli.llm.decision.not_installed"),
            border_style="yellow",
            box=box.ROUNDED,
        ))
    while True:
        choice = Prompt.ask(t("cli.llm.prompt"), choices=choices, default=default)
        backend = mapping[choice]
        if backend == "decision" and not available:
            console.print(Panel(
                t("cli.llm.decision.install_hint"),
                title=t("cli.llm.decision.not_installed"),
                border_style="yellow",
                box=box.ROUNDED,
            ))
            continue
        clear_console()
        return backend


def _prompt_lm_studio_flow() -> tuple[Mode, str, str, Optional[int]]:
    available_models = get_lm_studio_models()

    if not available_models and check_lm_studio_installed() and not _is_lm_studio_server_running():
        start_lm_studio_server()
        available_models = get_lm_studio_models(timeout=8)

    if not available_models and not check_lm_studio_installed():
        console.print(Panel(
            t("cli.lmstudio.not_found"),
            title=t("cli.lmstudio.not_found_title"),
            border_style="red",
            box=box.ROUNDED,
        ))

        install_choice = Prompt.ask(t("cli.lmstudio.install_choice"), choices=["1", "2", "3"], default="1")

        if install_choice == "1":
            install_lm_studio()
        elif install_choice == "2":
            if open_lm_studio_download_page():
                console.print(t("cli.lmstudio.browser_opened"))
            else:
                console.print(t("cli.lmstudio.browser_failed"))
        else:
            console.print(t("cli.lmstudio.install_skipped"))

    if not available_models:
        console.print(Panel(
            t("cli.lmstudio.required"),
            title=t("cli.lmstudio.required_title"),
            border_style="red",
            box=box.ROUNDED,
        ))
        if Confirm.ask(t("cli.lmstudio.auto_download_confirm"), default=True):
            model_to_download = Prompt.ask(t("cli.lmstudio.hf_model_prompt")).strip()
            if model_to_download and ensure_lm_studio_model(model_to_download, available_models=available_models):
                available_models = get_lm_studio_models(timeout=8)
                
        if not available_models:
            Prompt.ask(t("cli.lmstudio.press_enter_refresh"))
            available_models = get_lm_studio_models()

        if not available_models:
            console.print(t("cli.fast.still_no_models"))
            return Mode.FAST, "qwen3.5:2B", "lm_studio", None

    mt = Table(box=None, show_header=False, padding=(0, 2))
    mt.add_column(style="bold yellow", width=4)
    mt.add_column(style="bold")
    for idx, model in enumerate(available_models, start=1):
        mt.add_row(f"[{idx}]", model)
    console.print(Panel(mt, title="[bold cyan]LM Studio Model[/bold cyan]", border_style="cyan", box=box.ROUNDED))

    choices = [str(i) for i in range(1, len(available_models) + 1)]
    model_choice = Prompt.ask("[bold]Model[/bold]", choices=choices, default="1")
    selected_model = available_models[int(model_choice) - 1]

    # Yeni Özellik: Model arka planda VRAM'e yükleniyor
    preload_model_in_background(selected_model, "lm_studio")
    
    return Mode.PRO, selected_model, "lm_studio", None

def _prompt_decision_flow() -> tuple[Mode, str, str, Optional[int]]:
    model_id = DECISION_MODEL_ID
    console.print(Panel(
        t("cli.decision.selected", model=model_id),
        title=t("cli.decision.title"),
        border_style="cyan",
        box=box.ROUNDED,
    ))
    if not is_model_cached(model_id):
        console.print(Panel(
            t(
                "cli.decision.first_run",
                model=model_id,
                size=DEFAULT_MODEL_SIZE_LABEL,
                license=DEFAULT_MODEL_LICENSE,
            ),
            title=t("cli.decision.first_run_title"),
            border_style="yellow",
            box=box.ROUNDED,
        ))
    return Mode.PRO, model_id, "decision", None


def prompt_mode() -> tuple[Mode, str, str, Optional[int]]:
    table = Table(box=None, show_header=False, padding=(0, 2))
    table.add_column(style="bold yellow", width=4)
    table.add_column(style="bold", width=6)
    table.add_column(style="dim")
    table.add_row("[1]", "Fast", t("cli.mode.fast_desc"))
    table.add_row("[2]", "Pro", t("cli.mode.pro_desc"))
    console.print(Panel(table, title=t("cli.mode.title"), border_style="cyan", box=box.ROUNDED))
    choice = Prompt.ask(t("cli.mode.prompt"), choices=["1", "2"], default="1")
    mode = Mode.FAST if choice == "1" else Mode.PRO
    
    if mode == Mode.PRO:
        llm_backend = prompt_llm_backend()
        if llm_backend == "decision":
            return _prompt_decision_flow()
        if llm_backend == "lm_studio":
            return _prompt_lm_studio_flow()

        console.print("\n[bold cyan]Select Ollama model:[/bold cyan]")
        available_models = get_ollama_models()

        if not available_models:
            if not check_ollama_installed():
                console.print(Panel(
                    t("cli.ollama.dependency_missing"),
                    title=t("cli.ollama.dependency_missing_title"), border_style="red"
                ))
                if Confirm.ask(t("cli.ollama.install_confirm"), default=True):
                    if install_ollama():
                        console.print(t("cli.ollama.installed_starting"))
                        time.sleep(2)
                        if start_ollama():
                            available_models = get_ollama_models()
                            if not available_models:
                                show_ollama_next_steps(t("cli.ollama.reason.no_model"))
                                return Mode.FAST, "qwen3.5:2B", llm_backend
                        else:
                            show_ollama_next_steps(t("cli.ollama.reason.auto_start_failed"))
                            return Mode.FAST, "qwen3.5:2B", llm_backend
                    else:
                        show_ollama_next_steps(t("cli.ollama.reason.install_incomplete"))
                        return Mode.FAST, "qwen3.5:2B", llm_backend
                else:
                    show_ollama_next_steps(t("cli.ollama.reason.install_skipped"))
                    console.print(t("cli.fast.switching"))
                    return Mode.FAST, "qwen3.5:2B", llm_backend

            console.print(t("cli.ollama.not_running_or_no_model"))
            if Confirm.ask(t("cli.ollama.auto_start_confirm"), default=True):
                if start_ollama():
                    available_models = get_ollama_models()
                else:
                    console.print(t("cli.ollama.start_failed"))
            else:
                console.print(t("cli.ollama.manual_start"))
                console.print("  terminal/cmd => ollama serve")
                Prompt.ask(t("cli.ollama.press_enter_refresh"))
                available_models = get_ollama_models()

            if not available_models:
                console.print(t("cli.fast.still_no_models"))
                return Mode.FAST, "qwen3.5:2B", llm_backend

        mt = Table(box=None, show_header=False, padding=(0, 2))
        mt.add_column(style="bold yellow", width=4)
        mt.add_column(style="bold")
        mt.add_column(style="dim")
        
        recommended_models = [
            ("qwen3.5:0.8B", "Lightweight", "Fast"),
            ("qwen3.5:2B", "Recommended", "Balanced"),
            ("qwen3.5:4B", "Recommended", "Slower"),
        ]

        SPEED_COLOR = {
            "Fast": "[bold green]Fast[/bold green]",
            "Balanced": "[bold yellow]Balanced[/bold yellow]",
            "Slower": "[bold red]Slower[/bold red]",
        }

        available_models_lower = [m.lower() for m in available_models]
        available_models_set = set(available_models_lower)
        recommended_names = [name for name, _, _ in recommended_models]
        recommended_names_lower = [name.lower() for name in recommended_names]
        recommended_names_set = set(recommended_names_lower)

        for idx, (rec_model, badge, speed) in enumerate(recommended_models, start=1):
            is_available = rec_model.lower() in available_models_set
            status = t("cli.ollama.model_status.available") if is_available else t("cli.ollama.model_status.missing")
            colored_speed = SPEED_COLOR.get(speed, speed)
            mt.add_row(f"[{idx}]", rec_model, status + f" ({badge}) " + colored_speed)
        
        non_rec_models = [m for m in available_models if m.lower() not in recommended_names_set]
        
        for idx, md in enumerate(non_rec_models, start=len(recommended_models) + 1):
            mt.add_row(f"[{idx}]", md, "")
        
        console.print(Panel(mt, title="[bold cyan]Ollama Model[/bold cyan]", border_style="cyan", box=box.ROUNDED))

        choices = [str(i) for i in range(1, len(recommended_models) + len(non_rec_models) + 1)]
        model_choice = Prompt.ask("[bold]Model[/bold]", choices=choices, default="1")
        
        if int(model_choice) <= len(recommended_models):
            model = recommended_models[int(model_choice) - 1][0]
        else:
            idx = int(model_choice) - len(recommended_models) - 1
            model = non_rec_models[idx]
        
        if model.lower() in recommended_names_set and model.lower() not in available_models_set:
            if not ensure_ollama_model(model, available_models=available_models):
                console.print(t("cli.fast.model_not_ready"))
                return Mode.FAST, "qwen3.5:2B", llm_backend

        # Yeni Özellik: Model arka planda VRAM'e yükleniyor
        preload_model_in_background(model, llm_backend)

        return mode, model, llm_backend, None

    return mode, "qwen3.5:2B", "ollama", None

def prompt_credentials(
    provider: Provider,
    preset_username: Optional[str] = None,
    preset_password: Optional[str] = None,
    endpoint: tuple[str, int, bool] | None = None,
) -> tuple[str, str]:
    if not preset_password:
        saved_creds = _get_saved_credentials(provider, endpoint=endpoint)
        if saved_creds and (not preset_username or preset_username.strip() == saved_creds[0]):
            saved_username, saved_password = saved_creds
            console.print(t("cli.creds.using_saved", username=saved_username))
            session_state.used_saved_credentials = True
            return saved_username, saved_password

    if provider == Provider.GMAIL:
        username = preset_username.strip() if preset_username else _prompt_email(t("cli.creds.gmail_email_label"))
        console.print(Panel(
            t("cli.creds.gmail.steps"),
            title="[bold yellow]Gmail App Password[/bold yellow]", border_style="yellow", box=box.ROUNDED,
        ))
    elif provider == Provider.PROTON:
        username = preset_username.strip() if preset_username else _prompt_email(t("cli.creds.proton_email_label"))
    elif provider in (
        Provider.ICLOUD,
        Provider.YAHOO,
        Provider.FASTMAIL,
        Provider.ZOHO,
        Provider.GMX,
        Provider.MAILCOM,
    ):
        key = provider.value
        if preset_username:
            username = preset_username.strip()
        elif provider == Provider.ICLOUD:
            username = _prompt_nonempty(t(f"cli.creds.{key}.email_label"))
        else:
            username = _prompt_email(t(f"cli.creds.{key}.email_label"))
        console.print(Panel(
            t(f"cli.creds.{key}.help"),
            title=t(f"cli.creds.{key}.help_title"),
            border_style="cyan",
            box=box.ROUNDED,
        ))
    else:
        username = preset_username.strip() if preset_username else Prompt.ask(t("cli.creds.imap_username_prompt")).strip()

    password = preset_password if preset_password else getpass.getpass(t("cli.creds.password_prompt"))

    if Confirm.ask(t("cli.creds.save_confirm"), default=True):
        if _save_credentials(provider, username, password, endpoint=endpoint):
            console.print(t("cli.creds.saved"))
        else:
            console.print(t("cli.creds.save_failed"))

    clear_console()
    return username, password


# --- Keywords ve Uninstall ---

def handle_keywords(list_flag: bool, add_w: Optional[str], rm_w: Optional[str], add_b: Optional[str], rm_b: Optional[str]) -> bool:
    handled = False
    if list_flag:
        w, b = list_keywords()
        console.print(Panel(
            f"[bold cyan]Whitelist ({len(w)} keywords):[/bold cyan]\n" + (", ".join(w) if w else "[dim]Empty[/dim]"),
            title="[bold green]Keywords[/bold green]", border_style="green", box=box.ROUNDED,
        ))
        console.print(Panel(
            f"[bold red]Blacklist ({len(b)} keywords):[/bold red]\n" + (", ".join(b) if b else "[dim]Empty[/dim]"),
            border_style="red", box=box.ROUNDED,
        ))
        handled = True

    if add_w:
        if add_to_whitelist(add_w):
            console.print(f"[green]Added '{add_w}' to whitelist.[/green]")
        else:
            console.print(f"[yellow]'{add_w}' already exists in whitelist.[/yellow]")
        handled = True

    if rm_w:
        if remove_from_whitelist(rm_w):
            console.print(f"[green]Removed '{rm_w}' from whitelist.[/green]")
        else:
            console.print(f"[yellow]'{rm_w}' not found in whitelist.[/yellow]")
        handled = True

    if add_b:
        if add_to_blacklist(add_b):
            console.print(f"[green]Added '{add_b}' to blacklist.[/green]")
        else:
            console.print(f"[yellow]'{add_b}' already exists in blacklist.[/yellow]")
        handled = True

    if rm_b:
        if remove_from_blacklist(rm_b):
            console.print(f"[green]Removed '{rm_b}' from blacklist.[/green]")
        else:
            console.print(f"[yellow]'{rm_b}' not found in blacklist.[/yellow]")
        handled = True

    return handled

_UNINSTALL_FILE_TARGETS = (
    "mailshift.db",
    "mailshift.db-wal",
    "mailshift.db-shm",
    "mailshift.db-journal",
    "worker_profiles.json",
    "power_user_settings.json",
    "whitelist.json",
    "blacklist.json",
    "last_account.json",
)
_UNINSTALL_DIR_TARGETS = ("logs",)


def _resolve_uninstall_data_dir() -> Path:
    override = (os.environ.get("MAILSHIFT_DATA_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path(ROOT_DIR).expanduser().resolve()


def _collect_uninstall_targets(base_path: Path) -> list[Path]:
    if base_path == PACKAGE_DIR or (
        (base_path / "pyproject.toml").is_file()
        and (base_path / "src" / "mailshift").is_dir()
    ):
        return []

    targets: list[Path] = []
    for name in (*_UNINSTALL_FILE_TARGETS, *_UNINSTALL_DIR_TARGETS):
        target = base_path / name
        if target.is_symlink() or target.resolve() != target:
            continue
        if target.exists():
            targets.append(target)
    return targets


def _credential_keys() -> list[tuple[str, str]]:
    keys: list[tuple[str, str]] = []
    for provider in Provider:
        keys.append((_KEYRING_SERVICE, f"{provider.value}:username"))
        keys.append((_KEYRING_SERVICE, f"{provider.value}:password"))
        keys.append((_KEYRING_SERVICE, f"{provider.value}:credentials"))
    return keys


def _delete_saved_credentials() -> int:
    removed = 0
    for service, key in _credential_keys():
        try:
            keyring.delete_password(service, key)
            removed += 1
        except Exception:
            continue
    return removed


def handle_uninstall() -> None:
    base_path = _resolve_uninstall_data_dir()
    targets = _collect_uninstall_targets(base_path)
    keyring_label = t("cli.uninstall.keyring_label", service=_KEYRING_SERVICE)

    console.print(Panel(
        t("cli.uninstall.title"),
        border_style="red",
        box=box.ROUNDED,
    ))
    console.print(t("cli.uninstall.items_to_delete"))
    for target in targets:
        console.print(f"  • {target}")
    console.print(f"  • {keyring_label}")
    console.print(t("cli.uninstall.data_dir", path=base_path))

    if not Confirm.ask(
        t("cli.uninstall.confirm"),
        default=False,
    ):
        console.print(t("cli.uninstall.cancelled"))
        return

    console.print(t("cli.uninstall.starting"))
    items_removed = []

    for target in targets:
        try:
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
            items_removed.append(f"  • {target}")
        except OSError as exc:
            console.print(t("cli.uninstall.delete_failed", target=target, error=exc))

    if _delete_saved_credentials():
        items_removed.append(f"  • {keyring_label}")

    try:
        if base_path.is_dir() and not any(base_path.iterdir()):
            base_path.rmdir()
    except OSError:
        pass

    console.print(t("cli.uninstall.removed"))
    for item in items_removed:
        console.print(item)

    console.print(Panel(
        t("cli.uninstall.done"),
        border_style="green",
        box=box.ROUNDED,
    ))
