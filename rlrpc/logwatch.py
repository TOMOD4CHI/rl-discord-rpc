"""Tail Rocket League's Launch.log for map loads.

The Stats API is silent outside matches (main menu, and depending on the
build freeplay/training/replays), so the log fills those gaps. Log formats
are not a documented contract: patterns are deliberately loose and every
miss degrades to "In menus" rather than wrong data.
"""
from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import AsyncIterator

log = logging.getLogger(__name__)

LOADMAP_RE = re.compile(r"LoadMap:\s*(?:[^\s?]*[/\\])?([A-Za-z0-9_]+)(\S*)", re.I)
GAMEINFO_RE = re.compile(r"GameInfo_([A-Za-z_]+?)_TA(?![A-Za-z])", re.I)


def parse_line(line: str) -> tuple[str, str] | None:
    """Return (map_name, gameinfo_kind) for a map-load line, else None."""
    m = LOADMAP_RE.search(line)
    if not m:
        return None
    g = GAMEINFO_RE.search(m.group(2)) or GAMEINFO_RE.search(line)
    kind = g.group(1).lower() if g else ""
    # Freeplay loads the normal Soccar game info and marks itself with an option:
    #   LoadMap: EuroStadium_Night_P?Game=TAGame.GameInfo_Soccar_TA?GameTags=Freeplay
    # Custom training packs use their own game info (GameInfo_TrainingEditor_TA).
    opts = m.group(2).lower()
    tags = re.search(r"[?&]gametags=([^?&\s]*)", opts)
    if (tags and "freeplay" in tags.group(1)) or (kind in ("", "tutorial") and "freeplay" in opts):
        kind = "freeplay"
    return m.group(1), kind


async def tail_map_loads(path: Path, poll: float = 1.0) -> AsyncIterator[tuple[str, str]]:
    """Follow the log forever, surviving the game recreating it on launch."""
    pos = None
    ident = None
    while True:
        try:
            st = path.stat()
        except FileNotFoundError:
            await asyncio.sleep(poll * 3)
            continue
        # st_ino is the file id on NTFS too; it changes when the game recreates the log.
        cur_ident = st.st_ino
        if pos is None:
            pos, ident = _replay_last_map(path), cur_ident
            if pos[1]:
                yield pos[1]
            pos = pos[0]
        elif st.st_size < pos or cur_ident != ident:
            log.info("Launch.log rotated; following new file")
            pos, ident = 0, cur_ident
        if st.st_size > pos:
            try:
                with open(path, "rb") as f:
                    f.seek(pos)
                    data = f.read()
                # only consume complete lines
                cut = data.rfind(b"\n") + 1
                pos += cut
                for raw in data[:cut].splitlines():
                    hit = parse_line(raw.decode("utf-8", "replace"))
                    if hit:
                        yield hit
            except OSError as e:
                log.debug("log read failed: %s", e)
        await asyncio.sleep(poll)


def _replay_last_map(path: Path) -> tuple[int, tuple[str, str] | None]:
    """On startup (game already running), recover the current map from the existing log."""
    last = None
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return 0, None
    cut = data.rfind(b"\n") + 1
    for raw in data[:cut].splitlines():
        hit = parse_line(raw.decode("utf-8", "replace"))
        if hit:
            last = hit
    return cut, last
