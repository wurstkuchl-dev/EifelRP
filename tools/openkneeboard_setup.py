"""EifelRP Career Edition - add the phone to OpenKneeboard for VR (experimental).

Adds two browser tabs (map and phone) to the active OpenKneeboard profile and places the first
kneeboard at the lower left next to the steering wheel. Your other tabs, kneeboards, key bindings
and settings stay as they are.

    py -3 tools\\openkneeboard_setup.py            test run, only shows what would be written
    py -3 tools\\openkneeboard_setup.py --write    backs up the settings, then writes
    py -3 tools\\openkneeboard_setup.py --remove   backs up the settings, then removes the two tabs

Close OpenKneeboard first, it would overwrite the files on exit. To fine-tune the position use
Settings > VR in OpenKneeboard. Running this script with --write again resets it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any

SETTINGS = Path(os.environ.get("LOCALAPPDATA", "")) / "OpenKneeboard" / "Settings"
URL = "http://127.0.0.1:8765/vr.html?screen="
TAB_MAP = "{b7a0e6f2-3c51-4d0e-9a64-0e1f5d2c8a01}"
TAB_PHONE = "{b7a0e6f2-3c51-4d0e-9a64-0e1f5d2c8a02}"

# Metres and radians, relative to your head when recentring. RX 0 = upright, negative = tilted back.
# The phone grows to 1.5 times its size while you look at it.
VR_CONFIG = {
    "Pose": {"X": -0.38, "EyeY": -0.32, "Z": -0.60, "RX": -0.30, "RY": 0.50, "RZ": 0.0},
    "MaximumPhysicalSize": {"Width": 0.15, "Height": 0.26},
    "EnableGazeZoom": True,
    "ZoomScale": 1.5,
    "DisplayArea": "ContentOnly",
}


def make_tab(guid: str, title: str, screen: str) -> dict[str, Any]:
    return {
        "ID": guid,
        "Title": title,
        "Type": "Browser",
        "Settings": {
            "URI": URL + screen,
            "InitialSize": {"Width": 900, "Height": 1818},
            "IntegrateWithSimHub": False,
            "TransparentBackground": True,
            "ExposeOpenKneeboardAPIs": True,
        },
    }


def load(path: Path, default: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else default


def vr_state_file() -> Path:
    """Next to the settings backups: the VR block the first kneeboard had before --write."""
    return SETTINGS.parent / "EifelRP-previous-vr.json"


def is_running() -> bool:
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq OpenKneeboardApp.exe", "/NH"],
        capture_output=True, encoding="oem", errors="replace",
    ).stdout
    return "OpenKneeboardApp" in out


def main() -> None:
    args = set(sys.argv[1:])
    if args - {"--write", "--remove"} or len(args) > 1:
        sys.exit(__doc__)
    remove = "--remove" in args
    if not (SETTINGS / "Profiles.json").exists():
        sys.exit("No settings found. Start OpenKneeboard once and close it again.")
    if args and is_running():
        sys.exit("OpenKneeboard is still running. Close it and try again.")

    guid = load(SETTINGS / "Profiles.json", {})["ActiveProfile"]
    profile = SETTINGS / "Profiles" / guid.strip("{}")

    old_tabs = load(profile / "Tabs.json", [])
    installed = any(t.get("ID") in (TAB_MAP, TAB_PHONE) for t in old_tabs)
    tabs = [t for t in old_tabs if t.get("ID") not in (TAB_MAP, TAB_PHONE)]
    views = load(profile / "Views.json", {"Views": []})
    saved = load(vr_state_file(), {})
    if remove:
        if guid in saved and views["Views"]:
            if saved[guid] is None:
                views["Views"][0].pop("VR", None)
            else:
                views["Views"][0]["VR"] = saved[guid]
        for view in views["Views"]:
            if view.get("DefaultTabID") in (TAB_MAP, TAB_PHONE):
                del view["DefaultTabID"]
    else:
        tabs = [make_tab(TAB_MAP, "EifelRP Map", "maps"), make_tab(TAB_PHONE, "EifelRP Phone", "home")] + tabs
        if not views["Views"]:
            views["Views"].append({"Name": "Kneeboard 1"})
        view = views["Views"][0]
        previous = view.get("VR")
        # Running --write again must not overwrite the saved original with our own position
        if not installed and (previous or {}).get("Config") != VR_CONFIG:
            saved[guid] = previous
        view["VR"] = {"Enabled": True, "Type": "Independent", "Config": VR_CONFIG}
        view["DefaultTabID"] = TAB_MAP

    files = {"Tabs.json": tabs, "Views.json": views}
    print(f"Profile: {profile}")
    if not args:
        for name, data in files.items():
            print(f"--- {name}\n{json.dumps(data, indent=2, ensure_ascii=False)}")
        print("\nTest run, nothing changed. To write: --write")
        return

    backup = SETTINGS.parent / f"Settings-backup-{time.strftime('%Y%m%d-%H%M%S')}"
    shutil.copytree(SETTINGS, backup)
    if remove:
        if guid not in saved:
            print("No saved VR position, the kneeboard stays where it is.")
        saved.pop(guid, None)
    for name, data in files.items():
        (profile / name).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    vr_state_file().write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
    print(f"Done. Previous settings: {backup}")


if __name__ == "__main__":
    main()
