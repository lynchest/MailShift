from pathlib import Path

# Resolve the package directory first. In a source checkout this file lives at
# <repo>/src/mailshift/utils/paths.py, so the project root is two levels above
# the package directory. In an installed wheel it lives in site-packages and
# the project markers are absent; fall back to the package directory, which
# also contains the bundled default keyword files.
_PACKAGE_DIR = Path(__file__).resolve().parent.parent
_SOURCE_ROOT = _PACKAGE_DIR.parent.parent.resolve()

if (_SOURCE_ROOT / "pyproject.toml").is_file() and (_SOURCE_ROOT / "src" / "mailshift").is_dir():
    ROOT_DIR = _SOURCE_ROOT
else:
    ROOT_DIR = _PACKAGE_DIR


def get_path(relative_path: str) -> Path:
    """Get absolute path relative to the project root and prevent path traversal."""
    target_path = (ROOT_DIR / relative_path).resolve()

    if not target_path.is_relative_to(ROOT_DIR):
        raise ValueError(f"Path traversal attempt detected: {relative_path}")

    return target_path
