# Rocket League Discord Rich Presence (EAC-safe)

Shows your Rocket League activity on Discord: menus, training, replays, and live matches with mode, arena, score, clock and your own stats. It behaves the same with Easy Anti-Cheat **on or off**.

## Why it works under EAC

The app never touches the game process. It reads no memory, injects no DLL and loads no BakkesMod. Its three inputs are all outside the game:

| Source | Gives | EAC impact |
|---|---|---|
| Process list (name only) | Game open/closed | None (same as Task Manager) |
| **Official Stats API** (`localhost:49123`) | Match created/ended, score, clock, OT, arena, players, goals | Official Psyonix interface for overlays |
| `Launch.log` on disk | Map loads → menus / training / replay | Plain file read |

A BakkesMod plugin could add data such as playlist or MMR, but only while EAC is off, so the presence would differ between the two modes. This design gives up that data so it works the same way in both.

## Setup (Windows)

1. Install Python 3.11+, then run `pip install -r requirements.txt`.
2. Discord Developer Portal → **New Application**, and name it `Rocket League`. That name is what friends see. Copy the **Application ID**.
   Under *Rich Presence → Art Assets*, upload images with the keys `rocketleague`, `blue` and `orange`.
3. Copy `config.example.toml` to `config.toml` and set `discord_client_id`. Setting `player_name` is optional.
4. Run `python -m rlrpc`. On the first run it sets `PacketSendRate` in `TAGame/Config/DefaultStatsAPI.ini` (or `TAStatsAPI.ini`). **Restart Rocket League once** after that.
   If the install folder is under Program Files and needs admin rights, the app tells you. Set `PacketSendRate=10` in that file by hand.
5. **Start with Windows (recommended):** run
   `powershell -ExecutionPolicy Bypass -File tools\install-startup.ps1`.
   This runs the app hidden at logon (`pythonw`). It idles until `RocketLeague.exe` appears, so it works with any launcher: Steam, Epic, Slipstream or `-noeac`. With no console, logs go to `rlrpc.log` next to `config.toml`. Run the script again with `-Remove` to uninstall.
   To build an exe instead, run `pyinstaller -F -w -n rlrpc run.py` and put `config.toml` next to it.

## What it shows

- `In menus`, with session time
- `Free Play` / `Custom Training` / `Training` with the arena and time spent, and no scoreboard. The log identifies free play (`GameTags=Freeplay`) and custom training (`GameInfo_TrainingEditor_TA`) straight away. Otherwise, a lobby where only one team ever has players becomes `Training` after 3 s, and shows `Loading in` with no score until then.
- `Watching a replay` (from the log)
- `2v2 · DFH Stadium` / `Blue 2 – 1`, with a live countdown, `(OT)` counting up in overtime, and the small icon showing `2G 1A 3S · 420 pts`
- `Won · Blue 3 – 1` for 45 s after the match ends

## Known limits

- **Ranked vs Casual and MMR are not shown.** The Stats API does not expose the playlist. The format (`2v2`) comes from the player count.
- If `player_name` is empty, the app treats the first player the camera follows as "you". Set `player_name` if you often start the app mid-match while spectating.
- A private match with nobody on the other team also shows as `Training`. That's intentional, since there's no real score to show.
- The `Launch.log` line formats are not a documented contract. If training or replay detection misses, the app falls back to `In menus`. Set `debug = true` to see which map loads it parses.
- Discord limits presence updates to about 5 per 20 s. The app sends an update only when something visible changes, or when the clock drifts by more than 5 s.

## Development

```
pytest -q                       # unit tests (parser, state machine, ini)
python tools/fake_rl.py         # fake Stats API that plays a 2v2 match, so no game is needed
```

Layout: `statsapi.py` (stream parser), `logwatch.py`, `gamepaths.py` (ini/log discovery), `state.py` (pure state machine → activity), `discord_ipc.py` (dependency-free IPC client), `__main__.py` (async wiring).
