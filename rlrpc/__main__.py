"""Rocket League Discord Rich Presence. Run: python -m rlrpc [config.toml]

Every data source here is external to the game process:
  - process list (is RocketLeague.exe running?)
  - the official Stats API on localhost
  - Launch.log on disk
so behaviour is identical with Easy Anti-Cheat on or off.
"""
from __future__ import annotations

import asyncio
import logging
import sys
import time
import tomllib
from pathlib import Path

import psutil

from . import gamepaths
from .discord_ipc import DiscordError, DiscordIPC
from .logwatch import tail_map_loads
from .state import Config, GameState
from .statsapi import stream_events

log = logging.getLogger("rlrpc")

PROCESS_NAMES = {"rocketleague.exe", "rocketleague"}
MIN_SEND_INTERVAL = 4.0   # Discord allows ~5 activity updates / 20 s
CLOCK_DRIFT_TOLERANCE_MS = 5000


def load_config(path: Path) -> dict:
    if path.exists():
        with open(path, "rb") as f:
            return tomllib.load(f)
    return {}


def game_running() -> bool:
    # Name-only enumeration: never opens the game with memory-read rights.
    for p in psutil.process_iter(["name"]):
        if (p.info.get("name") or "").lower() in PROCESS_NAMES:
            return True
    return False


async def watch_process(st: GameState, poll: float = 3.0) -> None:
    while True:
        running = await asyncio.to_thread(game_running)
        if running != st.running:
            log.info("Rocket League %s", "started" if running else "closed")
        st.on_process(running, time.time())
        await asyncio.sleep(poll)


async def watch_stats(st: GameState, port: int) -> None:
    backoff = 2.0
    last_lobby = None
    while True:
        if not st.running:
            await asyncio.sleep(2)
            continue
        try:
            async for name, data in stream_events("127.0.0.1", port):
                if not st.stats_connected:
                    st.on_stats_connection(True)
                    backoff = 2.0
                st.on_event(name, data, time.time())
                if name == "UpdateState" and log.isEnabledFor(logging.DEBUG):
                    lobby = sorted((p.get("TeamNum"), p.get("Name")) for p in data.get("Players") or [])
                    if lobby != last_lobby:
                        log.debug("lobby (team, name): %s", lobby)
                        last_lobby = lobby
        except OSError as e:
            log.debug("Stats API unavailable: %s", e)
        if st.stats_connected:
            log.info("Stats API disconnected")
        st.on_stats_connection(False)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 1.5, 15)


async def watch_log(st: GameState, path: Path) -> None:
    async for map_name, mode in tail_map_loads(path):
        log.debug("map load: %s (%s)", map_name, mode)
        st.on_log_map(map_name, mode, time.time())


def _needs_send(new: dict | None, old: dict | None) -> bool:
    if (new is None) != (old is None):
        return True
    if new is None:
        return False
    strip = lambda a: {k: v for k, v in a.items() if k != "timestamps"}
    if strip(new) != strip(old):
        return True
    nt, ot = new.get("timestamps", {}), old.get("timestamps", {})
    if nt.keys() != ot.keys():
        return True
    return any(abs(nt[k] - ot[k]) > CLOCK_DRIFT_TOLERANCE_MS for k in nt)


async def publish(st: GameState, client_id: str) -> None:
    ipc = DiscordIPC(client_id)
    last_sent: dict | None = None
    last_time = 0.0
    while True:
        await asyncio.sleep(1)
        act = st.activity(time.time())
        if not _needs_send(act, last_sent) or time.time() - last_time < MIN_SEND_INTERVAL:
            continue
        try:
            if not ipc.connected:
                if act is None:
                    continue
                await asyncio.to_thread(ipc.connect)
                log.info("Connected to Discord")
            await asyncio.to_thread(ipc.set_activity, act)
            last_sent, last_time = act, time.time()
            log.info("Presence: %s | %s", (act or {}).get("details", "cleared"), (act or {}).get("state", ""))
        except (DiscordError, OSError) as e:
            log.warning("Discord: %s (will retry)", e)
            ipc.close()
            last_sent, last_time = None, time.time() + 10  # back off ~15 s


async def main_async(cfg_path: Path) -> None:
    raw = load_config(cfg_path)
    client_id = str(raw.get("discord_client_id", "")).strip()
    if not client_id:
        log.error("discord_client_id is not set in %s", cfg_path)
        sys.exit(f"Set discord_client_id in {cfg_path} (see README).")

    port, changed = gamepaths.ensure_stats_api_enabled(raw.get("game_dir", ""), int(raw.get("stats_rate", 10)))
    if changed:
        log.warning("Stats API was just enabled: restart Rocket League once for it to take effect.")
    port = int(raw.get("stats_port") or port)

    st = GameState(Config(
        player_name=raw.get("player_name", ""),
        show_score=raw.get("show_score", True),
        show_personal_stats=raw.get("show_personal_stats", True),
        large_image=raw.get("large_image", "rocketleague"),
    ))
    log_path = gamepaths.launch_log_path(raw.get("log_path", ""))
    log.info("Stats API port %d, log %s", port, log_path)

    await asyncio.gather(
        watch_process(st),
        watch_stats(st, port),
        watch_log(st, log_path),
        publish(st, client_id),
    )


def other_instances() -> list[tuple[int, str]]:
    """Other running copies of this app (any version, python -m rlrpc / run.py / rlrpc.exe).

    Two copies both talking to Discord fight over the presence, and Discord may keep
    showing the older one's status.
    """
    me = psutil.Process()
    mine = {me.pid} | {p.pid for p in me.parents()}
    found = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if p.info["pid"] in mine:
                continue
            name = (p.info.get("name") or "").lower()
            cmd = " ".join(p.info.get("cmdline") or []).lower()
            if name.startswith("rlrpc") or ("python" in name and ("-m rlrpc" in cmd or cmd.endswith("run.py"))):
                found.append((p.info["pid"], " ".join(p.info.get("cmdline") or []) or name))
        except (psutil.Error, OSError):
            continue
    return found


def default_config_path() -> Path:
    """config.toml in the current folder, else next to the exe / project, so a
    startup shortcut works whatever its "Start in" folder is."""
    cands = [Path.cwd() / "config.toml"]
    if getattr(sys, "frozen", False):
        cands.append(Path(sys.executable).resolve().parent / "config.toml")
    cands.append(Path(__file__).resolve().parent.parent / "config.toml")
    return next((c for c in cands if c.exists()), cands[0])


def setup_logging(raw: dict, cfg_path: Path) -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:  # None under pythonw (no console)
        handlers.append(logging.StreamHandler())
    log_file = raw.get("log_file") or ("" if sys.stderr is not None else "rlrpc.log")
    if log_file:
        from logging.handlers import RotatingFileHandler
        path = Path(log_file)
        if not path.is_absolute():
            path = cfg_path.resolve().parent / path
        handlers.append(RotatingFileHandler(path, maxBytes=1_000_000, backupCount=2, encoding="utf-8"))
    for h in handlers:
        h.setFormatter(fmt)
    logging.basicConfig(level=logging.DEBUG if raw.get("debug") else logging.INFO,
                        handlers=handlers or [logging.NullHandler()])


def main() -> None:
    cfg_path = Path(sys.argv[1]) if len(sys.argv) > 1 else default_config_path()
    raw = load_config(cfg_path)
    setup_logging(raw, cfg_path)
    others = other_instances()
    if others:
        for pid, cmd in others:
            log.error("Already running: PID %d  %s", pid, cmd)
        log.error("Another copy of rlrpc is running; exiting.")
        sys.exit("Another copy of rlrpc is running and would fight over the Discord presence.\n"
                 "Stop it first, e.g.:  taskkill /F /PID " + " /PID ".join(str(p) for p, _ in others))
    try:
        asyncio.run(main_async(cfg_path))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
