from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

FORBIDDEN_SUBSTRINGS = (
    "openlistkit_blueprint",
    "openlistkit_architecture.html",
    "blueprint",
    "rea_evidence",
    "ghidra",
)
FORBIDDEN_PREFIXES = ("rea_",)
FORBIDDEN_EXACT_NAMES = (".env", ".env.local", ".env.prod")
ALLOWED_ENV_TEMPLATES = {
    ".env.example",
    "deploy/prod/.env.prod.example",
}
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", ".next", "__pycache__", ".pytest_cache"}


def _find_leak_violation(rel_path: str) -> str | None:
    norm = Path(rel_path).as_posix()
    while norm.startswith("./"):
        norm = norm[2:]
    parts = Path(norm).parts
    lower = norm.lower()
    name = parts[-1].lower() if parts else lower

    if any(part.lower() == "scratch" for part in parts):
        return f"Forbidden scratch path in repo: {norm}"
    if any(sub in lower for sub in FORBIDDEN_SUBSTRINGS):
        return f"Forbidden file/path in repo: {norm}"
    if any(part.lower().startswith(pref) for part in parts for pref in FORBIDDEN_PREFIXES):
        return f"Forbidden REA file/path in repo: {norm}"
    if name.endswith((".pem", ".key")):
        return f"Forbidden key/certificate file in repo: {norm}"
    if norm in ALLOWED_ENV_TEMPLATES:
        return None
    if name in FORBIDDEN_EXACT_NAMES or name == ".env" or name.startswith(".env."):
        return f"Forbidden .env secret file in repo: {norm}"
    return None


def test_no_secret_or_blueprint_or_rea_leaks_in_repo() -> None:
    # 1. Check git-tracked files
    tracked = subprocess.check_output(
        ["git", "ls-files"],
        cwd=str(REPO_ROOT),
        text=True,
    ).splitlines()
    for rel_path in tracked:
        violation = _find_leak_violation(rel_path)
        assert violation is None, f"Tracked leak violation: {violation}"

    # 2. Walk working tree (including untracked files outside virtualenvs/build caches)
    for root, dirs, files in os.walk(REPO_ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        rel_root = Path(root).relative_to(REPO_ROOT)
        assert "scratch" not in [p.lower() for p in rel_root.parts], (
            f"scratch directory found inside repo: {rel_root}"
        )
        for fname in files:
            rel_path = (rel_root / fname).as_posix()
            violation = _find_leak_violation(rel_path)
            assert violation is None, f"Working tree leak violation: {violation}"


def test_leak_audit_permits_templates_and_rejects_forbidden_files() -> None:
    assert _find_leak_violation(".env.example") is None
    assert _find_leak_violation("deploy/prod/.env.prod.example") is None

    for forbidden in (
        ".env",
        ".env.local",
        ".env.prod",
        "deploy/prod/.env.prod",
        "certs/server.pem",
        "dkim_private.key",
        "docs/openlistkit_blueprint.md",
        "docs/product_blueprint_notes.md",
        "rea_evidence/screenshot.png",
        "rea_capture.png",
        "ghidra_dump.txt",
        "scratch/temp.py",
    ):
        assert _find_leak_violation(forbidden) is not None, f"Expected violation for {forbidden}"
