from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

FORBIDDEN_SUBSTRINGS = (
    "openlistkit_blueprint",
    "openlistkit_architecture.html",
    "rea_evidence",
)
FORBIDDEN_PREFIXES = ("rea_",)
FORBIDDEN_EXACT_NAMES = (".env", ".env.local")
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", ".next", "__pycache__", ".pytest_cache"}


def test_no_secret_or_blueprint_or_rea_leaks_in_repo() -> None:
    # 1. Check git-tracked files
    tracked = subprocess.check_output(
        ["git", "ls-files"],
        cwd=str(REPO_ROOT),
        text=True,
    ).splitlines()
    for rel_path in tracked:
        lower = rel_path.lower()
        name = Path(rel_path).name.lower()
        assert not any(sub in lower for sub in FORBIDDEN_SUBSTRINGS), f"Forbidden tracked file: {rel_path}"
        assert not any(name.startswith(pref) for pref in FORBIDDEN_PREFIXES), f"Forbidden REA tracked file: {rel_path}"
        assert name not in FORBIDDEN_EXACT_NAMES, f"Forbidden secret tracked file: {rel_path}"
        assert not name.endswith(".pem") and not name.endswith(".key"), f"Forbidden key file tracked: {rel_path}"

    # 2. Walk working tree (including untracked files outside virtualenvs/build caches)
    for root, dirs, files in os.walk(REPO_ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        rel_root = Path(root).relative_to(REPO_ROOT)
        assert "scratch" not in rel_root.parts, f"scratch directory found inside repo: {rel_root}"
        for fname in files:
            rel_path = (rel_root / fname).as_posix()
            lower = rel_path.lower()
            name = fname.lower()
            assert not any(sub in lower for sub in FORBIDDEN_SUBSTRINGS), f"Forbidden file in repo: {rel_path}"
            assert not any(name.startswith(pref) for pref in FORBIDDEN_PREFIXES), f"Forbidden REA file in repo: {rel_path}"
            assert name not in FORBIDDEN_EXACT_NAMES, f"Forbidden .env secret file in repo: {rel_path}"
            assert not name.endswith(".pem") and not name.endswith(".key"), f"Forbidden key file in repo: {rel_path}"
