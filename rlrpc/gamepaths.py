"""Locate the Rocket League install, its Stats API ini, and Launch.log.

Only plain file I/O: nothing here touches the game process.
"""
from __future__ import annotations

import glob
import json
import logging
import os
import re
import sys
from pathlib import Path

log = logging.getLogger(__name__)

STATS_SECTION = "[TAGame.MatchStatsExporter_TA]"
DEFAULT_PORT = 49123


def _documents() -> Path:
    if sys.platform == "win32":
        try:  # honours OneDrive-redirected Documents folders
            import ctypes
            from ctypes import wintypes

            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)  # CSIDL_PERSONAL
            if buf.value:
                return Path(buf.value)
        except Exception:
            pass
    return Path.home() / "Documents"


def user_rl_dir() -> Path:
    return _documents() / "My Games" / "Rocket League" / "TAGame"


def find_install_dirs() -> list[Path]:
    found: list[Path] = []
    # Epic Games Store manifests
    pd = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    for item in glob.glob(os.path.join(pd, "Epic", "EpicGamesLauncher", "Data", "Manifests", "*.item")):
        try:
            with open(item, encoding="utf-8") as f:
                m = json.load(f)
            if "rocket league" in m.get("DisplayName", "").lower():
                found.append(Path(m["InstallLocation"]))
        except (OSError, ValueError, KeyError):
            continue
    # Steam libraries
    steam_roots = [
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Steam",
        Path.home() / ".local/share/Steam",
        Path.home() / ".steam/steam",
    ]
    for root in steam_roots:
        vdf = root / "steamapps" / "libraryfolders.vdf"
        libs = [root]
        if vdf.exists():
            try:
                libs += [Path(p.replace("\\\\", "\\")) for p in
                         re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="replace"))]
            except OSError:
                pass
        for lib in libs:
            cand = lib / "steamapps" / "common" / "rocketleague"
            if cand.exists():
                found.append(cand)
    # de-dup, keep order
    seen, out = set(), []
    for p in found:
        k = str(p).lower()
        if k not in seen and p.exists():
            seen.add(k)
            out.append(p)
    return out


def stats_ini_candidates(game_dir: str = "") -> list[Path]:
    dirs = [Path(game_dir)] if game_dir else find_install_dirs()
    c = [d / "TAGame" / "Config" / "DefaultStatsAPI.ini" for d in dirs]
    c.append(user_rl_dir() / "Config" / "TAStatsAPI.ini")
    return [p for p in c if p.exists()]


def _get(text: str, key: str) -> str | None:
    m = re.search(rf"^\s*{key}\s*=\s*([^\r\n;]*)", text, re.M | re.I)
    return m.group(1).strip() if m else None


def _set(text: str, key: str, value: str) -> str:
    pat = re.compile(rf"^(\s*{key}\s*=).*$", re.M | re.I)
    if pat.search(text):
        return pat.sub(lambda m: m.group(1) + value, text, count=1)
    if STATS_SECTION.lower() not in text.lower():
        text = text.rstrip() + f"\n\n{STATS_SECTION}\n"
    idx = text.lower().index(STATS_SECTION.lower()) + len(STATS_SECTION)
    return text[:idx] + f"\n{key}={value}" + text[idx:]


def ensure_stats_api_enabled(game_dir: str = "", rate: int = 10) -> tuple[int, bool]:
    """Make sure PacketSendRate > 0. Returns (port, changed).

    `changed` means the game must be restarted before the API turns on.
    Event packets (goals, match start/end) fire regardless of the rate;
    the rate only governs UpdateState, which we need for score/clock/players.
    """
    port, changed = DEFAULT_PORT, False
    paths = stats_ini_candidates(game_dir)
    if not paths:
        log.warning("No Stats API ini found. Set game_dir in config.toml, or create "
                    "<RL install>/TAGame/Config/DefaultStatsAPI.ini with:\n%s\nPort=%d\nPacketSendRate=%d",
                    STATS_SECTION, DEFAULT_PORT, rate)
        return port, False
    for p in paths:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
            try:
                cur = float(_get(text, "PacketSendRate") or 0)
            except ValueError:
                cur = 0.0
            if cur <= 0:
                p.write_text(_set(text, "PacketSendRate", str(rate)), encoding="utf-8")
                log.info("Enabled Stats API in %s (PacketSendRate=%d)", p, rate)
                changed = True
            try:
                port = int(_get(p.read_text(encoding="utf-8"), "Port") or port)
            except ValueError:
                pass
        except PermissionError:
            log.error("No permission to edit %s. Run once as admin, or set PacketSendRate=%d there manually.", p, rate)
        except OSError as e:
            log.error("Could not update %s: %s", p, e)
    return port, changed


def launch_log_path(override: str = "") -> Path:
    return Path(override) if override else user_rl_dir() / "Logs" / "Launch.log"
