#!/usr/bin/env python3
"""
EifelRP — Clean Public Release ZIP Packager
===========================================
Builds a verified, portable ZIP archive inside `dist/` ready for OverTake.gg
or GitHub Releases. Automatically:
  - Excludes personal saves, SQLite DBs/WALs, Phase 0 logs, map caches, and __pycache__
  - Compiles every Python module before packaging
  - Scans every included text file to block accidental personal path/username leaks
  - Wraps files cleanly under a single `EifelRP/` root folder inside the ZIP
  - Adds `release_files.json` (version and SHA-256 of every file) to the ZIP and writes `<zip name>.sha256`
    next to it. The built-in updater needs both files as release assets, see backend/update_apply.py

Usage:
    python tools/build_release_zip.py
    python tools/build_release_zip.py --version v0.1.0
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
from pathlib import Path
import py_compile
import subprocess
import sys
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from backend import extras, update_apply

DEFAULT_VERSION_TAG = f"career-v{extras.EDITION_VERSION}"
LIST_NAME = update_apply.LIST_NAME

# Always excluded regardless of .gitignore edits
HARD_EXCLUDED_DIRS = {".git", ".github", "__pycache__", ".venv", "venv", "env", "dist", "build", ".vscode", ".idea"}
HARD_EXCLUDED_REL = {
    "data/pois.json",
    "data/pois_demo.json",
    "data/eifel_vectors.json",
    "data/phase0_file_report.txt",
    "data/phase0_snapshots.jsonl",
}
HARD_EXCLUDED_EXTS = {".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite", ".sqlite3", ".pyc", ".pyo", ".zip", ".log"}
FORBIDDEN_STRINGS = ("C:\\Users\\", "C:/Users/", "Saved Games\\ACE\\MoTec", "Saved Games/ACE/MoTec")


def _load_gitignore(repo: Path) -> list[str]:
    gi = repo / ".gitignore"
    if not gi.is_file():
        return []
    return [
        ln.strip()
        for ln in gi.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]


def _is_ignored(rel: str, patterns: list[str]) -> bool:
    parts = rel.split("/")
    if any(p in HARD_EXCLUDED_DIRS for p in parts[:-1]):
        return True
    if rel in HARD_EXCLUDED_REL:
        return True
    name_low = parts[-1].lower()
    if any(name_low.endswith(ext) for ext in HARD_EXCLUDED_EXTS):
        return True

    ignored = False
    for pat in patterns:
        neg = pat.startswith("!")
        p = pat[1:] if neg else pat
        if p.endswith("/"):
            matched = p[:-1] in parts[:-1]
        elif "/" in p:
            matched = fnmatch.fnmatch(rel, p)
        else:
            matched = fnmatch.fnmatch(parts[-1], p)
        if matched:
            ignored = not neg
    return ignored


def list_release_files(repo: Path = REPO_ROOT) -> list[tuple[Path, str]]:
    """Files under version control only, so backups or notes lying around never end up in the ZIP."""
    try:
        out = subprocess.run(["git", "-C", str(repo), "ls-files", "-z"], capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, "stderr", b"") or str(exc).encode()
        raise RuntimeError(
            "Cannot build the release: 'git ls-files' failed. Run this from a git checkout with git installed. "
            + detail.decode("utf-8", errors="replace").strip()
        ) from exc
    patterns = _load_gitignore(repo)
    # The updater refuses anything below data/. EifelRP creates the folder itself.
    rels = sorted(
        r for r in out.decode("utf-8").split("\0") if r and not r.startswith("data/") and not _is_ignored(r, patterns)
    )
    missing = [r for r in rels if not (repo / r).is_file()]
    if missing:
        raise RuntimeError(f"Blocked release: tracked file(s) missing on disk: {', '.join(missing[:5])}")
    return [(repo / r, r) for r in rels]


def build_release_zip(version: str = DEFAULT_VERSION_TAG, out_dir: Path | None = None) -> Path:
    ver = version.strip()
    if not ver:
        ver = DEFAULT_VERSION_TAG
    files = list_release_files(REPO_ROOT)

    if not files:
        raise RuntimeError("No release files matched.")

    # Pre-flight verification: compile all Python modules + verify .bat encoding/CRLF + scan for personal paths
    py_count = 0
    for fp, rel in files:
        if fp.suffix == ".py":
            py_compile.compile(str(fp), doraise=True)
            py_count += 1
        if fp.suffix.lower() in (".bat", ".cmd"):
            raw = fp.read_bytes()
            if any(b > 127 for b in raw):
                raise RuntimeError(f"Blocked release: non-ASCII byte found in Windows batch file {rel}")
            if b"\n" in raw.replace(b"\r\n", b""):
                raise RuntimeError(f"Blocked release: Unix LF line ending found in Windows batch file {rel} (must be CRLF)")
        if fp.suffix.lower() in (".ogg", ".mp3", ".wav", ".png", ".jpg", ".jpeg", ".webp", ".ico"):
            continue
        text = fp.read_text(encoding="utf-8", errors="ignore")
        low = text.lower()
        for bad in FORBIDDEN_STRINGS:
            if bad.lower() in low and rel != "tools/build_release_zip.py":
                raise RuntimeError(f"Blocked release: forbidden string '{bad}' found in {rel}")

    target_dir = out_dir or (REPO_ROOT / "dist")
    target_dir.mkdir(parents=True, exist_ok=True)
    zip_name = f"eifelrp-{ver}.zip"
    zip_path = target_dir / zip_name

    checksums: dict[str, str] = {}
    with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for fp, rel in files:
            data = fp.read_bytes()
            checksums[rel] = hashlib.sha256(data).hexdigest()
            zf.writestr(zipfile.ZipInfo.from_file(fp, f"EifelRP/{rel}"), data, zipfile.ZIP_DEFLATED, 9)
        listing = {"version": extras.EDITION_VERSION, "files": checksums}
        zf.writestr(f"EifelRP/{LIST_NAME}", json.dumps(listing, indent=1) + "\n")

    sha256 = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    sum_path = target_dir / f"{zip_name}.sha256"
    sum_path.write_text(f"{sha256}  {zip_name}\n", encoding="ascii", newline="\n")
    size_kb = zip_path.stat().st_size / 1024.0
    print(f"[OK] Built release archive: {zip_path}")
    print(f"     Files   : {len(files)} ({py_count} Python modules compiled & verified)")
    print(f"     Size    : {size_kb:.1f} KB")
    print(f"     SHA-256 : {sha256}")
    print(f"     Upload  : {zip_name} and {sum_path.name}, release tag v{extras.EDITION_VERSION}")
    return zip_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Package a clean EifelRP release ZIP.")
    parser.add_argument("--version", default=DEFAULT_VERSION_TAG, help=f"Version tag for the archive filename (default: {DEFAULT_VERSION_TAG})")
    args = parser.parse_args()
    build_release_zip(version=args.version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
