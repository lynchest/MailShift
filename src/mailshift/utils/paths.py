from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Mapping, Optional

# The package directory. In a source checkout this file lives at
# <repo>/src/mailshift/utils/paths.py, so the project root is two levels above
# the package directory. In an installed wheel it lives in site-packages and
# the project markers are absent.
PACKAGE_DIR = Path(__file__).resolve().parent.parent
_SOURCE_ROOT = PACKAGE_DIR.parent.parent.resolve()

if (_SOURCE_ROOT / "pyproject.toml").is_file() and (_SOURCE_ROOT / "src" / "mailshift").is_dir():
    _IS_SOURCE_CHECKOUT = True
    LEGACY_DATA_DIR = _SOURCE_ROOT
else:
    _IS_SOURCE_CHECKOUT = False
    LEGACY_DATA_DIR = PACKAGE_DIR

_DEFAULT_KEYWORD_FILES = ("whitelist.json", "blacklist.json")
_LEGACY_DATA_ENTRIES = (
    "mailshift.db",
    "mailshift.db-wal",
    "mailshift.db-shm",
    "mailshift.db-journal",
    "logs",
    "worker_profiles.json",
    "power_user_settings.json",
    "whitelist.json",
    "blacklist.json",
)

_INITIALIZED_DATA_DIRS: set[Path] = set()


def resolve_user_data_dir(
    platform: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
) -> Path:
    """Resolve the per-user mutable data directory using platform conventions.

    ``MAILSHIFT_DATA_DIR`` overrides the platform default.
    """
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env
    home_dir = Path(home).expanduser() if home is not None else Path.home()

    override = (env.get("MAILSHIFT_DATA_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve()

    if platform == "win32":
        base = (env.get("LOCALAPPDATA") or env.get("APPDATA") or "").strip()
        if base:
            return (Path(base).expanduser() / "MailShift").resolve()
        return (home_dir / "AppData" / "Local" / "MailShift").resolve()

    if platform == "darwin":
        return (home_dir / "Library" / "Application Support" / "MailShift").resolve()

    xdg = (env.get("XDG_DATA_HOME") or "").strip()
    base_dir = Path(xdg).expanduser() if xdg else home_dir / ".local" / "share"
    return (base_dir / "mailshift").resolve()


def get_data_dir() -> Path:
    """Return the active mutable data directory (honoring runtime env override)."""
    override = (os.environ.get("MAILSHIFT_DATA_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return ROOT_DIR


DATA_DIR = resolve_user_data_dir()
# Backwards-compatible name for the root of MailShift's mutable user data.
ROOT_DIR = DATA_DIR


def get_default_keyword_path(filename: str) -> Optional[Path]:
    """Locate a packaged default keyword list (wheel package or source repo root)."""
    candidates = [PACKAGE_DIR / filename]
    if LEGACY_DATA_DIR != PACKAGE_DIR:
        candidates.append(LEGACY_DATA_DIR / filename)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _legacy_migration_roots(legacy_dir: Optional[Path] = None) -> list[Path]:
    """Directories that may contain data written by older MailShift releases.

    Installed wheels also wrote runtime data two levels above the package
    directory (e.g. ``lib/python3.13`` or ``site-packages``' parent), so both
    that legacy install location and the current legacy directory are checked.
    The older install location comes first so real user data (such as a
    protecting whitelist) takes precedence over packaged defaults.
    """
    roots: list[Path] = []
    if not _IS_SOURCE_CHECKOUT:
        old_install_root = PACKAGE_DIR.parent.parent.resolve()
        if old_install_root != PACKAGE_DIR.resolve():
            roots.append(old_install_root)
    if legacy_dir is not None:
        candidate = Path(legacy_dir).resolve()
    else:
        candidate = Path(LEGACY_DATA_DIR).resolve()
    if candidate not in roots:
        roots.append(candidate)
    return roots


def _copy_tree_without_overwrite(source: Path, destination: Path) -> None:
    for entry in source.rglob("*"):
        target = destination / entry.relative_to(source)
        if entry.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif entry.is_file() and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(entry, target)


def initialize_user_data(
    data_dir: Optional[Path] = None,
    legacy_dir: Optional[Path] = None,
) -> Path:
    """Create the data directory, seed keyword defaults, and copy legacy data.

    Legacy files are migrated by copying only; existing sources are never
    deleted or moved. Existing destination files are never overwritten.
    """
    target_dir = Path(data_dir).resolve() if data_dir is not None else get_data_dir()

    target_dir.mkdir(parents=True, exist_ok=True)

    for legacy_root in _legacy_migration_roots(legacy_dir):
        if legacy_root == target_dir or not legacy_root.is_dir():
            continue
        for name in _LEGACY_DATA_ENTRIES:
            source = legacy_root / name
            destination = target_dir / name
            if not source.exists() or destination.exists():
                continue
            try:
                if source.is_dir():
                    _copy_tree_without_overwrite(source, destination)
                elif source.is_file():
                    shutil.copy2(source, destination)
            except OSError:
                continue

    for filename in _DEFAULT_KEYWORD_FILES:
        destination = target_dir / filename
        if destination.exists():
            continue
        default_path = get_default_keyword_path(filename)
        if default_path is None:
            continue
        try:
            if default_path.resolve() != destination.resolve():
                shutil.copy2(default_path, destination)
        except OSError:
            continue

    _INITIALIZED_DATA_DIRS.add(target_dir)
    return target_dir


def _ensure_initialized(data_dir: Path) -> None:
    if data_dir not in _INITIALIZED_DATA_DIRS:
        initialize_user_data(data_dir=data_dir)


def get_path(relative_path: str) -> Path:
    """Get absolute path relative to the user data directory and prevent path traversal."""
    base_dir = get_data_dir().resolve()
    target_path = (base_dir / relative_path).resolve()

    if not target_path.is_relative_to(base_dir):
        raise ValueError(f"Path traversal attempt detected: {relative_path}")

    _ensure_initialized(base_dir)
    return target_path
