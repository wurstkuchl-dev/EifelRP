"""
EifelRP Career Edition - downloads and installs a release (not part of upstream EifelRP).

Used by update_check.py before the program starts, never while it is running. Standard library only.

  1. Download the ZIP and its .sha256 file from the fixed release address into data/update/.
  2. Verify the checksum, every path in the ZIP and the file list inside it, then unpack to data/update/new/.
  3. Back up the program files and the save, written through to the disk.
  4. Swap file by file. Each swap is one atomic rename, so no file is ever missing or half written.

Up to step 4 nothing outside data/update/ changes, apart from the copy of the save in data/backups/. A journal
with the checksums of the old files is written before the swap: if a step fails, or the PC is switched off in
between, the old files are put back (at once, or at the next start). As long as data/update/journal.json
exists, the start scripts do not start EifelRP.
Nothing from the ZIP is executed here. The checksum is on the same GitHub account as the ZIP: it protects
against broken downloads, not against a stolen account.

The backup of the last update stays in data/update/vorher-<old version>/ ("-2" and so on is appended if the
name is taken). The copy of the save goes to data/backups/ with the other automatic copies, see backups.py.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import stat
import time
from typing import Any, Callable, Iterator
import urllib.error
import urllib.parse
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "data" / "update"
SAVE = ROOT / "data" / "eifel_rpg.db"
DEMO_SAVE = ROOT / "data" / "eifel_rpg_demo.db"

REPO = "wurstkuchl-dev/EifelRP"
USER_AGENT = "EifelRP-Career-Edition-update-check"
ZIP_ROOT = "EifelRP/"
LIST_NAME = "release_files.json"  # {"version": "...", "files": {"path": "sha256"}}, see tools/build_release_zip.py
REQUIRED = ("backend/extras.py", "backend/overlay.py", "backend/server.py", "backend/update_apply.py",
            "backend/update_check.py", "start_browser_only.bat", "start_eifelrp.bat", "start_vr.bat")
# Swapped last and in this order. An interrupted update may leave the new version of this file next to the old
# update_check.py, never the other way round. So recover(), WORK, lock(), RollbackError and the format of the
# journal have to stay compatible with older versions.
SWAP_LAST = ("backend/console_de.py", "backend/extras.py", "backend/single_instance.py", "backend/update_apply.py",
             "backend/update_check.py", LIST_NAME)

MAX_ZIP_BYTES = 60 * 1024 * 1024
MAX_UNPACKED_BYTES = 250 * 1024 * 1024
MAX_FILES = 5000
SOCKET_TIMEOUT_SEC = 10.0
DOWNLOAD_TIMEOUT_SEC = 180.0  # whole download
LOCK_TIMEOUT_SEC = 300.0

_VERSION_RE = re.compile(r"v?([0-9]{1,6}(?:\.[0-9]{1,6}){0,3})")
_PART_RE = re.compile(r"[A-Za-z0-9_.\- ]*[A-Za-z0-9_\-]")  # no colon, no trailing dot or space
_DEVICE_RE = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.I)


class UpdateError(Exception):
    """The update was not installed, the old version is complete."""


class Busy(UpdateError):
    """Another start holds the lock for too long."""


class ConfirmNeeded(Exception):
    """The release would replace further files of the user. Nothing was changed yet."""

    def __init__(self, files: list[str]) -> None:
        super().__init__(", ".join(files))
        self.files = files


class RollbackError(Exception):
    """The old version could not be restored completely. The next start tries again."""


# --- Versions


def parse_version(text: object) -> tuple[int, ...] | None:
    """'v0.10.0' or '0.2' -> tuple of numbers. Anything else (also suffixes like '-beta') -> None."""
    m = _VERSION_RE.fullmatch(text.strip()) if isinstance(text, str) else None
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


def is_newer(remote: tuple[int, ...], local: tuple[int, ...]) -> bool:
    """Numeric comparison; missing parts count as 0 (0.2 == 0.2.0)."""
    n = max(len(remote), len(local))
    return remote + (0,) * (n - len(remote)) > local + (0,) * (n - len(local))


# --- Network


def test_server() -> str | None:
    """EIFELRP_UPDATE_URL (tests only) if it points to this PC. Any other address is refused."""
    url = os.environ.get("EIFELRP_UPDATE_URL")
    if not url:
        return None
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "http" or parts.hostname != "127.0.0.1":
        raise UpdateError("EIFELRP_UPDATE_URL only accepts http://127.0.0.1")
    return url


def _allowed(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    test = test_server()
    if test:
        return parts.scheme == "http" and parts.netloc == urllib.parse.urlsplit(test).netloc
    if parts.scheme != "https" or parts.username or parts.port not in (None, 443):
        return False
    host = parts.hostname or ""
    return (
        host == "api.github.com"
        or (host == "github.com" and parts.path.startswith(f"/{REPO}/releases/download/"))
        or host in ("release-assets.githubusercontent.com", "objects.githubusercontent.com")  # GitHub's file storage
    )


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if not _allowed(newurl):
            raise urllib.error.URLError("redirect to an unexpected address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(url: str, timeout: float, accept: str = "*/*") -> Any:
    if not _allowed(url):
        raise UpdateError("unexpected download address")
    handlers: list[Any] = [_Redirects()]
    if test_server():
        handlers.append(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def zip_asset(names: set[str], version: tuple[int, ...]) -> str | None:
    """Name of the release ZIP among the release assets, None without a ZIP or without its checksum file."""
    for name in sorted(names):
        m = re.fullmatch(r"eifelrp-career-v([0-9.]+)\.zip", name)
        if m and parse_version(m.group(1)) == version and f"{name}.sha256" in names:
            return name
    return None


def _download(url: str, target: Path, max_bytes: int) -> None:
    end = time.monotonic() + DOWNLOAD_TIMEOUT_SEC
    size = 0
    with open_url(url, SOCKET_TIMEOUT_SEC) as resp, target.open("wb") as out:
        expected = resp.headers.get("Content-Length")
        while chunk := resp.read1(65536):
            size += len(chunk)
            if size > max_bytes:
                raise UpdateError("download is too large")
            if time.monotonic() > end:
                raise UpdateError("download took too long")
            out.write(chunk)
    if expected is not None and expected.isdigit() and int(expected) != size:
        raise UpdateError("download is incomplete")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _has(path: Path, digest: str) -> bool:
    return path.is_file() and _sha256(path) == digest


def _fetch(tag: str, zip_name: str) -> Path:
    if parse_version(tag) is None or zip_asset({zip_name, f"{zip_name}.sha256"}, parse_version(tag)) is None:
        raise UpdateError("unexpected release name")
    test = test_server()
    base = urllib.parse.urljoin(test, "/download") if test else f"https://github.com/{REPO}/releases/download"
    sum_file, zip_file = WORK / "download.sha256", WORK / "download.zip"
    _download(f"{base}/{tag}/{zip_name}.sha256", sum_file, 1024)
    text = sum_file.read_text(encoding="ascii", errors="replace").strip()
    m = re.fullmatch(r"([0-9a-fA-F]{64}) [ *]" + re.escape(zip_name), text)
    if not m:
        raise UpdateError("checksum file is not readable")
    _download(f"{base}/{tag}/{zip_name}", zip_file, MAX_ZIP_BYTES)
    if not _has(zip_file, m.group(1).lower()):
        raise UpdateError("checksum does not match")
    return zip_file


# --- Paths and file lists


def _safe(rel: object) -> bool:
    """True for a plain relative path inside the program folder that is not below data/ or .git/."""
    if not isinstance(rel, str) or len(rel) > 200:
        return False
    parts = rel.split("/")
    return (
        all(_PART_RE.fullmatch(p) and not p.startswith(" ") and not _DEVICE_RE.fullmatch(p) for p in parts)
        and parts[0].lower() not in ("data", ".git")
        # a link inside the program folder must not lead elsewhere either
        and (ROOT / rel).parent.resolve().is_relative_to(ROOT)
        and not (ROOT / rel).parent.resolve().is_relative_to((ROOT / "data").resolve())
    )


def _parse_list(raw: bytes) -> tuple[str, dict[str, str]]:
    data = json.loads(raw.decode("utf-8"))
    files = data["files"]
    if not isinstance(files, dict) or not all(_safe(r) and isinstance(h, str) for r, h in files.items()):
        raise ValueError("unexpected entry")
    return str(data["version"]), files


def installed_files() -> dict[str, str] | None:
    """Checksums of the installed release, None if the list is missing or unreadable."""
    try:
        return _parse_list((ROOT / LIST_NAME).read_bytes())[1]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def modified_files() -> list[str] | None:
    """Program files changed since the installation. None if that cannot be told."""
    files = installed_files()
    if files is None:
        return None
    return [r for r, digest in files.items() if (ROOT / r).is_file() and _sha256(ROOT / r) != digest]


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _read_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    """Read in blocks and count: the size in the directory of the ZIP may be wrong, ZipFile.read() trusts it."""
    data = bytearray()
    with zf.open(info) as f:
        while chunk := f.read(65536):
            data += chunk
            if len(data) > limit:
                raise UpdateError("ZIP is too large")
    return bytes(data)


def _unpack(zip_path: Path, version: str, target: Path) -> dict[str, str]:
    """Check everything first, then write. Returns the files of the release with their checksums."""
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED_BYTES:
            raise UpdateError("ZIP is too large")
        entries: dict[str, zipfile.ZipInfo] = {}
        seen: set[str] = set()
        for info in infos:
            # orig_filename: zipfile replaces backslashes and cuts at a null byte in filename
            name = info.orig_filename
            rel = name.removeprefix(ZIP_ROOT)
            if rel == name or not _safe(rel) or rel.lower() in seen or stat.S_ISLNK(info.external_attr >> 16):
                raise UpdateError(f"ZIP contains an unexpected path: {ascii(name)[:80]}")
            seen.add(rel.lower())
            entries[rel] = info
        if LIST_NAME not in entries:
            raise UpdateError("ZIP contains no file list")
        listed_version, files = _parse_list(_read_entry(zf, entries[LIST_NAME], MAX_UNPACKED_BYTES))
        if parse_version(listed_version) != parse_version(version):
            raise UpdateError("ZIP contains a different version")
        if set(files) != set(entries) - {LIST_NAME} or not set(REQUIRED) <= set(files):
            raise UpdateError("ZIP does not match its file list")
        left = MAX_UNPACKED_BYTES
        for rel, info in entries.items():
            data = _read_entry(zf, info, left)
            left -= len(data)
            if rel != LIST_NAME and hashlib.sha256(data).hexdigest() != files[rel]:
                raise UpdateError(f"wrong checksum for {rel}")
            if rel.endswith(".py"):
                compile(data, rel, "exec")  # only parsed, not run: the installed Python may be too old for it
            _write(target / rel, data)
    return files


# --- Swap and rollback


def _replace(src: Path, dst: Path) -> None:
    """Atomic rename. Virus scanners may hold a new file for a moment, so try a few times."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(5):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.2)


def _journal() -> Path:
    return WORK / "journal.json"


def _unfinished() -> Path:
    """Holds the name of a backup that is incomplete or no longer needed, see _clean_work()."""
    return WORK / "unfinished"


def _save_copies(backup: str) -> list[Path]:
    """The copies of the save in data/backups/ that belong to this backup."""
    name = re.compile(rf"{re.escape(SAVE.stem)}\.\d{{8}}-\d{{6}}-\d{{6}}\.{re.escape(backup)}\.db")
    return [p for p in (SAVE.parent / "backups").glob("*.db") if name.fullmatch(p.name)]


def _swap(new: Path, install: list[str], remove: list[str]) -> None:
    order = sorted(install, key=lambda r: (SWAP_LAST.index(r) if r in SWAP_LAST else -1, r))
    for rel in order:
        _replace(new / rel, ROOT / rel)
    for rel in remove:
        (ROOT / rel).unlink(missing_ok=True)


def _is_complete_release() -> bool:
    """True if every file matches release_files.json, e.g. after extracting a release ZIP by hand."""
    files = installed_files()
    return bool(files) and all(_has(ROOT / r, digest) for r, digest in files.items())


def _rollback() -> None:
    """
    Put the old files back. Can be repeated: files that already have their old content are not touched.

    Every backup file is checked first. If one that is needed is missing or damaged, nothing is changed or deleted.
    """
    try:
        journal = json.loads(_journal().read_text(encoding="utf-8"))
        backup, saved, added = str(journal["backup"]), dict(journal["saved"]), list(journal["added"])
        needed = [r for r, digest in saved.items() if not _has(ROOT / r, digest)]
        damaged = [r for r in needed if not _has(WORK / backup / r, saved[r])]
        if damaged:
            if not _is_complete_release():
                raise RollbackError("backup missing or damaged: " + ", ".join(damaged[:5]))
            needed, added = [], []  # repaired by hand, the journal is obsolete
        failed = []
        for rel in needed:
            try:
                _replace(WORK / backup / rel, ROOT / rel)
            except OSError:
                failed.append(rel)
        for rel in added:
            try:
                if (ROOT / rel).is_file():  # a folder here belongs to the user
                    (ROOT / rel).unlink()
            except OSError:
                failed.append(rel)
        if failed:
            raise RollbackError("in use: " + ", ".join(failed[:5]))
        _write(_unfinished(), backup.encode("utf-8"))
        _journal().unlink()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RollbackError(str(exc)) from exc


def recover() -> bool:
    """Undo an update that was interrupted (window closed, power loss). True if there was one."""
    if not _journal().exists():
        return False
    _rollback()
    _clean_work()
    return True


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _clean_work() -> None:
    """Remove everything temporary. Finished backups stay."""
    try:
        backup = _unfinished().read_text(encoding="utf-8")
        if backup.startswith("vorher-") and _PART_RE.fullmatch(backup):
            _remove(WORK / backup)
            for path in _save_copies(backup):
                _remove(path)
    except (OSError, ValueError):
        pass
    for path in WORK.glob("*"):
        if path.name != "lock" and "vorher-" not in path.name:
            _remove(path)


def _new_backup_name(old_version: str) -> str:
    name, n = f"vorher-{old_version}", 1
    while (WORK / name).exists() or _save_copies(name):
        n += 1
        name = f"vorher-{old_version}-{n}"
    return name


def _backup(files: list[str], name: str) -> dict[str, str]:
    """
    Copy the files and the save under their final names, so that nothing has to be renamed afterwards.
    Returns the checksums of the originals. Written through to the disk before the journal refers to them.
    """
    _write(_unfinished(), name.encode("utf-8"))
    digests = {}
    for rel in files:
        data = (ROOT / rel).read_bytes()
        digests[rel] = hashlib.sha256(data).hexdigest()
        _write(WORK / name / rel, data)
        shutil.copystat(ROOT / rel, WORK / name / rel)
    if SAVE.exists():
        # imported here: undoing an interrupted update must not depend on other files of the program
        from backend import backups

        with closing(sqlite3.connect(f"{SAVE.as_uri()}?mode=ro", uri=True)) as src:
            # SQLite flushes to the disk itself. Older copies stay until the new version is installed.
            backups.create(src, SAVE, name, tidy=False)
    return digests


def _drop_older_backups(name: str) -> None:
    for old in WORK.glob("*vorher-*"):
        if old.name != name:
            _remove(old)
    if SAVE.exists():
        from backend import backups  # already loaded by _backup(), so still the old version

        try:
            backups.prune(SAVE)
        except OSError:
            pass


def _check_places(files: list[str]) -> None:
    """A folder where the release has a file, or a file where it has a folder, cannot be swapped."""
    for rel in files:
        path = ROOT / rel
        above = [ROOT / p for p in Path(rel).parents]
        if path.is_dir() or any(p.exists() and not p.is_dir() for p in above):
            raise UpdateError(f"something else is in the place of {rel}")


def save_in_use() -> bool:
    """True if any program has the save open, e.g. EifelRP on a port of its own."""
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
    except (ImportError, AttributeError):
        return False
    for path in (SAVE, DEMO_SAVE):
        # read access, shared with nobody, existing file only: fails with 32 if someone else has it open
        handle = k32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
        if handle not in (None, wintypes.HANDLE(-1).value):
            k32.CloseHandle(handle)
        elif ctypes.get_last_error() == 32:
            return True
    return False


@contextmanager
def lock(on_wait: Callable[[], None]) -> Iterator[None]:
    """Only one start at a time may update. Waits for the other one. Windows frees the lock if a process dies."""
    try:
        import msvcrt
    except ImportError:
        yield
        return
    WORK.mkdir(parents=True, exist_ok=True)
    with (WORK / "lock").open("a+b") as f:
        end = time.monotonic() + LOCK_TIMEOUT_SEC
        waiting = False
        while True:
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() > end:
                    raise Busy("another start is still installing an update") from None
                if not waiting:
                    on_wait()
                    waiting = True
                time.sleep(0.25)
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


@contextmanager
def _no_ctrl_c() -> Iterator[None]:
    old = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, old)


def install(
    version: str,
    old_version: str,
    tag: str,
    zip_name: str,
    accepted: list[str] | None,
    is_running: Callable[[], bool],
    say: Callable[[str], None],
) -> str:
    """
    Install `version` and return the name of the backup below data/update/, "" if it was installed already.
    UpdateError or ConfirmNeeded: the old version is complete. Call it with lock() held.

    tag, zip_name: as on GitHub, see zip_asset().
    accepted: changed files the user has already agreed to replace, None if he agreed without a file list.
    If the release would replace more files than that, ConfirmNeeded is raised, so that nobody has to wait
    for the lock while the user is thinking.
    """
    if (ROOT / ".git").exists():
        raise UpdateError("this folder is a git checkout")
    try:
        recover()
        try:  # another start may have installed it while this one was still asking
            if parse_version(_parse_list((ROOT / LIST_NAME).read_bytes())[0]) == parse_version(version):
                return ""
        except (OSError, ValueError, KeyError, TypeError):
            pass
        _clean_work()
        say(f"Update: downloading v{version} ...")
        zip_path = _fetch(tag, zip_name)
        new = WORK / "new"
        files = _unpack(zip_path, version, new)
        say("Update: download verified, saving the old version ...")

        old_files = installed_files() or {}
        install_files = [*files, LIST_NAME]
        _check_places(install_files)
        existing = {r.lower() for r in old_files}
        if accepted is not None:
            changed = set(modified_files() or [])
            changed |= {r for r in files if r.lower() not in existing and (ROOT / r).is_file() and not _has(ROOT / r, files[r])}
            if more := sorted(changed - set(accepted)):
                raise ConfirmNeeded(more)
        new_names = {r.lower() for r in install_files}
        # Files the new version no longer has. Changed ones stay where they are.
        remove = [r for r, digest in old_files.items()
                  if r.lower() not in new_names and _has(ROOT / r, digest)]
        saved = sorted({r for r in (*install_files, *old_files) if (ROOT / r).is_file()})
        if is_running():
            raise UpdateError("EifelRP is running")
        backup = _new_backup_name(old_version)
        digests = _backup(saved, backup)
        saved_names = {r.lower() for r in saved}
        added = [r for r in install_files if r.lower() not in saved_names]

        with _no_ctrl_c():
            journal = {"backup": backup, "saved": digests, "added": added}
            _write(WORK / "journal.tmp", json.dumps(journal).encode("utf-8"))
            _replace(WORK / "journal.tmp", _journal())
            try:
                _unfinished().unlink()  # from here on the journal decides about the backup
                _swap(new, install_files, remove)
                _journal().unlink()  # from here on the new version counts
            except BaseException:
                _rollback()
                raise
            _drop_older_backups(backup)
        return backup
    except (UpdateError, ConfirmNeeded, RollbackError):
        raise
    except Exception as exc:  # network, disk, broken ZIP, syntax error: all mean "not installed"
        raise UpdateError(f"{type(exc).__name__}: {exc}"[:200]) from exc
    finally:
        if not _journal().exists():
            _clean_work()
