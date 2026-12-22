"""
EifelRP Career Edition - looks for a newer release at startup and offers to install it (not part of upstream EifelRP).

Called by start_eifelrp.bat and start_browser_only.bat right before the program starts. Standard
library only. The setting "updates" (Settings in the phone) decides what happens:

  ask   a small window (start_eifelrp.bat) or a question in the console (browser only, VR): now, later, skip
  auto  install without asking. Still asks if program files were changed by hand.
  off   no contact with GitHub at all. --no-update does the same for one start.

A git checkout only gets a notice, and so does a release without a checksum file. Downloading and
installing is done by update_apply.py.

The check must never prevent the start: without an answer from GitHub it ends after about 3 s and every
error becomes one short line. Only an update that failed halfway and could not be undone prevents it: the
exit code is 3 then, and the start scripts do not start the program while data/update/journal.json exists.

An interrupted update is undone before anything else of EifelRP is imported, because the files may be a mix
of two versions. Afterwards this script runs again from the start, with the restored files.

For tests only: EIFELRP_UPDATE_URL replaces the release address (http://127.0.0.1 only) and
EIFELRP_UPDATE_FAKE_VERSION our own version.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any, Callable

# Support running directly via `python backend\update_check.py`
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend import update_apply

EXIT_BROKEN = 3
RESTORED = "--restored"  # passed to the second run after an interrupted update was undone


def _wait_message() -> None:
    print("  Update: another start is installing an update, waiting ...")


def _broken(exc: BaseException) -> int:
    print("  [ERROR] An update failed and the old version could not be restored completely.")
    print(f"          Details: {exc}")
    print("          Close all programs that use this folder and start again. Your save is unchanged.")
    print("          If that does not help, extract the release ZIP over this folder.")
    return EXIT_BROKEN


def _recover_first() -> None:
    """Runs before the other imports. Ends the process if there was an interrupted update."""
    if not (update_apply.WORK / "journal.json").exists():
        return
    code = EXIT_BROKEN
    try:
        with update_apply.lock(_wait_message):
            # False: another start was in the middle of an update and has finished it by now
            extra = [RESTORED] if update_apply.recover() else []
        code = 0
    except BaseException as exc:
        try:
            from backend import console_de
            console_de.install()
        except Exception:
            pass  # English then
        _broken(exc)
    try:
        sys.stdout.flush()
        if code == 0:
            code = subprocess.call([sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], *extra])
    except BaseException:  # the files are fine again, so the start continues
        pass
    os._exit(code)


if __name__ == "__main__":
    _recover_first()

from backend import console_de, extras, single_instance  # noqa: E402
from backend.update_apply import is_newer, parse_version  # noqa: E402

API_URL = f"https://api.github.com/repos/{update_apply.REPO}/releases/latest"
TOTAL_TIMEOUT_SEC = 3.0   # covers everything, including name resolution and slow reads
MAX_BYTES = 262144        # never read more than this
PAUSE_SEC = 10
ANSWER_SEC = 30           # console question, no answer means "later"
SEEN_FILE = REPO_ROOT / "data" / "update_check.txt"
SKIP_FILE = REPO_ROOT / "data" / "update_skip.txt"


def _t(english: str, german: str) -> str:
    """For the window. Console messages are translated in console_de.py."""
    return german if extras.is_german() else english


# --- Release on GitHub


def _fetch_release(url: str, result: list) -> None:
    try:
        with update_apply.open_url(url, TOTAL_TIMEOUT_SEC, "application/vnd.github+json") as resp:
            data = json.loads(resp.read(MAX_BYTES).decode("utf-8", errors="replace"))
        if isinstance(data, dict):
            result.append(data)
    except Exception:
        pass  # empty result = "no answer"


def latest_release() -> dict[str, Any] | None:
    """GitHub's answer about the latest release or None. Returns after TOTAL_TIMEOUT_SEC at the latest."""
    result: list = []
    url = os.environ.get("EIFELRP_UPDATE_URL") or API_URL
    t = threading.Thread(target=_fetch_release, args=(url, result), daemon=True)
    t.start()
    t.join(TOTAL_TIMEOUT_SEC)
    return result[0] if result else None


def find_zip(release: dict[str, Any], version: tuple[int, ...]) -> str | None:
    """Name of the ZIP if it is attached to the release together with its checksum file."""
    assets = release.get("assets")
    names = {str(a.get("name")) for a in assets if isinstance(a, dict)} if isinstance(assets, list) else set()
    return update_apply.zip_asset(names, version)


def summary(body: object, count: int = 2, width: int = 150) -> list[str]:
    """The first list items of the release text as plain text, or its first lines if there is no list."""
    if not isinstance(body, str):
        return []
    lines = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    items = [ln[2:] for ln in lines if ln.startswith(("- ", "* "))] or lines
    out = []
    for text in items[:count]:
        text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
        text = "".join(c for c in re.sub(r"[*`]", "", text) if c.isprintable()).strip()
        if text:
            out.append(text if len(text) <= width else text[: width - 3].rstrip() + "...")
    return out


# --- Console


def _is_console_stdin() -> bool:
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetStdHandle.restype = wintypes.HANDLE
        k32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        mode = wintypes.DWORD()
        return bool(k32.GetConsoleMode(k32.GetStdHandle(-10), ctypes.byref(mode)))
    except Exception:
        return False


def _wait_key(seconds: int, prompt: Callable[[int], str], keys: str = "") -> str | None:
    """Count down until one of `keys` is pressed (empty: any key). None without an answer or without a terminal."""
    pressed = None
    try:
        import msvcrt
        if not _is_console_stdin():
            return None
        while msvcrt.kbhit():  # discard keys typed earlier
            msvcrt.getwch()
        end = time.monotonic() + seconds
        while pressed is None and (left := end - time.monotonic()) > 0:
            print("\r" + prompt(int(left) + 1), end="", flush=True)
            if msvcrt.kbhit():
                key = msvcrt.getwch()
                pressed = key if not keys or key in keys else None
            else:
                time.sleep(0.1)
        print("\r" + " " * 70 + "\r", end="", flush=True)
    except Exception:
        pass
    return pressed


def ask_console(new: str, old: str, notes: list[str], changed: list[str] | None) -> str:
    """'now', 'later' or 'skip'."""
    for line in notes:
        print(f"    - {line}")
    if changed is None:
        print("  Cannot tell whether you changed program files. The update replaces them, a copy is kept.")
    elif changed:
        print(f"  You changed these files, the update replaces them (a copy is kept): {_short(changed)}")
    print("  [1] Update now   [2] Later   [3] Skip this version")
    key = _wait_key(ANSWER_SEC, lambda left: f"  Your choice (later in {left} s)  ", "123")
    return {"1": "now", "3": "skip"}.get(key or "", "later")


def confirm_console(files: list[str]) -> bool:
    print(f"  The update also replaces these files, a copy is kept: {_short(files)}")
    print("  [1] Replace them   [2] Do not update")
    return _wait_key(ANSWER_SEC, lambda left: f"  Your choice (no update in {left} s)  ", "12") == "1"


def _short(files: list[str]) -> str:
    return ", ".join(files[:4]) + (f" (+{len(files) - 4})" if len(files) > 4 else "")


# --- Window


def _dialog(title: str, paragraphs: list[str], buttons: list[tuple[str, str]], default: str) -> str:
    """Small window with one button per answer. Closing it means `default`. Raises if there is no display."""
    import tkinter as tk

    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on scaled displays
    except Exception:
        pass
    answer = [default]
    root = tk.Tk()
    try:
        root.withdraw()
        root.title("EifelRP Career Edition")
        root.resizable(False, False)
        px = root.winfo_fpixels("1i") / 96
        frame = tk.Frame(root, padx=int(20 * px), pady=int(16 * px))
        frame.pack()
        wrap = int(440 * px)
        tk.Label(frame, text=title, font=("Segoe UI", 12, "bold"), justify="left", wraplength=wrap).pack(anchor="w")
        for text in paragraphs:
            tk.Label(frame, text=text, font=("Segoe UI", 10), justify="left", wraplength=wrap).pack(anchor="w", pady=(int(8 * px), 0))
        row = tk.Frame(frame)
        row.pack(anchor="e", pady=(int(18 * px), 0))

        def choose(value: str) -> None:
            answer[0] = value
            root.quit()

        for value, text in buttons:
            button = tk.Button(row, text=text, font=("Segoe UI", 10), padx=int(10 * px), command=lambda v=value: choose(v))
            button.pack(side="left", padx=(int(8 * px), 0))
            if value == default:
                button.focus_set()
        root.protocol("WM_DELETE_WINDOW", root.quit)
        root.bind("<Escape>", lambda _e: root.quit())
        root.bind_class("Button", "<Return>", lambda e: e.widget.invoke())
        root.update_idletasks()
        w, h = root.winfo_reqwidth(), root.winfo_reqheight()
        root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
        root.attributes("-topmost", True)
        root.deiconify()
        root.mainloop()
    finally:
        root.destroy()
    return answer[0]


def ask_window(new: str, old: str, notes: list[str], changed: list[str] | None) -> str:
    text = [_t(f"You have v{old}. Your save stays, a copy is made first.",
               f"Du hast v{old}. Dein Spielstand bleibt, vorher wird eine Kopie angelegt.")]
    if notes:
        text.insert(0, "\n".join(f"•  {line}" for line in notes))
    if changed is None:
        text.append(_t("Cannot tell whether you changed program files. The update replaces them, a copy is kept.",
                       "Ob du Programmdateien geändert hast, lässt sich nicht feststellen. Das Update ersetzt sie, eine Kopie bleibt."))
    elif changed:
        text.append(_t("You changed these files, the update replaces them (a copy is kept):",
                       "Diese Dateien hast du geändert, das Update ersetzt sie (eine Kopie bleibt):") + "\n" + _short(changed))
    return _dialog(
        _t(f"Version v{new} is available", f"Version v{new} ist erschienen"),
        text,
        [("now", _t("Update now", "Jetzt aktualisieren") if changed == [] else _t("Update anyway", "Trotzdem aktualisieren")),
         ("later", _t("Later", "Später")), ("skip", _t("Skip this version", "Diese Version überspringen"))],
        "later",
    )


def confirm_window(files: list[str]) -> bool:
    return _dialog(
        _t("Replace your own files?", "Eigene Dateien ersetzen?"),
        [_t("The update also replaces these files, a copy is kept:", "Das Update ersetzt auch diese Dateien, eine Kopie bleibt:")
         + "\n" + _short(files)],
        [("yes", _t("Replace", "Ersetzen")), ("no", _t("Do not update", "Nicht aktualisieren"))],
        "no",
    ) == "yes"


def _use_window() -> bool:
    return "--window" in sys.argv[1:] and not os.environ.get("EIFELRP_UPDATE_CONSOLE")


def _asked(window: Callable[..., Any], console: Callable[..., Any], *args: Any) -> Any:
    """Ask in a window if wanted, in the console if there is no tkinter or no display."""
    if _use_window():
        try:
            return window(*args)
        except Exception:  # ImportError, TclError
            pass
    return console(*args)


# --- Decision


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""


def _remember(path: Path, version: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(version + "\n", encoding="utf-8")
    except OSError:
        pass


def _is_running() -> bool:
    return single_instance.find_running() is not None or update_apply.save_in_use()


def _notice(new: str) -> None:
    """Only report the version, with a pause the first time."""
    if (REPO_ROOT / ".git").exists():
        print("  This folder is a git checkout, update it with git.")
    else:
        print("  To update, extract the ZIP over this folder. Your save game stays.")
    if _read(SEEN_FILE) != new:
        _remember(SEEN_FILE, new)
        _wait_key(PAUSE_SEC, lambda left: f"  Continuing in {left} s (any key skips)  ")


def _install(new: str, old: str, tag: str, zip_name: str, changed: list[str] | None) -> None:
    accepted = changed
    while True:
        try:
            with update_apply.lock(_wait_message):
                backup = update_apply.install(new, old, tag, zip_name, accepted, _is_running, lambda text: print("  " + text))
            break
        except update_apply.ConfirmNeeded as exc:  # asked without the lock, then downloaded again
            if not _asked(confirm_window, confirm_console, exc.files):
                print(f"  Update cancelled, v{old} starts.")
                return
            accepted = [*(accepted or []), *exc.files]
        except update_apply.Busy:
            raise
        except update_apply.UpdateError as exc:
            print(f"  Update failed: {exc}")
            print(f"  Nothing was changed, v{old} starts.")
            return
    if not backup:
        print(f"  Update: v{new} is already installed.")
        return
    print(f"  Update installed: v{new}. The old version is in data/update/{backup}.")
    if _read(update_apply.WORK / backup / "requirements.txt") != _read(REPO_ROOT / "requirements.txt"):
        print("  The required Python packages have changed. If EifelRP does not start: py -3 -m pip install -r requirements.txt")


def check() -> None:
    if "--no-update" in sys.argv[1:] or extras.settings["updates"] == "off":
        print("  Update check: switched off.")
        return
    old = os.environ.get("EIFELRP_UPDATE_FAKE_VERSION") or extras.EDITION_VERSION
    local = parse_version(old)
    if local is None:
        print("  Update check: own version not readable, skipped.")
        return
    release = latest_release()
    if release is None:
        print("  Update check: no answer from GitHub, skipped.")
        return
    tag = release.get("tag_name")
    remote = parse_version(tag)
    if remote is None:
        print("  Update check: answer not readable, skipped.")
        return
    tag = tag.strip()  # may be written differently than `new`, e.g. without "v"
    new = ".".join(map(str, remote))
    old = ".".join(map(str, local))
    if not is_newer(remote, local):
        print(f"  {extras.EDITION_NAME} v{old} is up to date.")
        return
    if _read(SKIP_FILE) == new:
        print(f"  Update check: v{new} is available, you chose to skip it.")
        return
    bar = "  " + "=" * 62
    print(bar)
    print(f"  NEW VERSION: v{new} is available (you have v{old}).")
    print(f"  Release: https://github.com/{update_apply.REPO}/releases/tag/{tag}")
    print(bar)
    zip_name = find_zip(release, remote)
    if (REPO_ROOT / ".git").exists() or zip_name is None:
        _notice(new)
        return
    if _is_running():
        print("  Update: EifelRP is running, not installed now.")
        return
    changed = update_apply.modified_files()
    if extras.settings["updates"] == "ask" or changed != []:
        answer = _asked(ask_window, ask_console, new, old, summary(release.get("body")), changed)
        if answer == "skip":
            _remember(SKIP_FILE, new)
            print(f"  v{new} is skipped. You will be asked again for the next version.")
        elif answer != "now":
            print("  Update: later. You will be asked again at the next start.")
        if answer != "now":
            return
    _install(new, old, tag, zip_name, changed)


def settle() -> None:
    """Undo an interrupted update, and wait while another start is installing one."""
    if not (update_apply.WORK / "lock").exists():
        return
    with update_apply.lock(_wait_message):
        if update_apply.recover():
            print("  Update: the last one was interrupted, the old version was restored.")


def main() -> int:
    code = 0
    try:
        console_de.install()  # umlauts must never raise an error, even with redirected output
        if RESTORED in sys.argv[1:]:
            print("  Update: the last one was interrupted, the old version was restored.")
        try:
            settle()
            try:
                check()
            except KeyboardInterrupt:
                pass
            settle()  # another start may have begun to install while this one was asking
        except update_apply.Busy as exc:  # do not wait a second time
            print(f"  Update failed: {exc}")
    except update_apply.RollbackError as exc:
        code = _broken(exc)
    except BaseException:  # also Ctrl+C: the start continues in any case
        pass
    try:
        print(flush=True)
    except Exception:
        pass
    # Do not wait for a request thread that still hangs (e.g. name resolution)
    os._exit(code)


if __name__ == "__main__":
    main()
