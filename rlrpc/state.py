"""Pure state machine: inputs (process, Stats API events, log map loads) -> Discord activity.

No I/O here, so it is fully unit-testable. Source priority:
  1. Stats API  (authoritative inside matches; official, works with EAC on or off)
  2. Launch.log (fills menu / freeplay / replay gaps)
  3. Process    (game open or not)
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .arenas import MODES, arena_name, is_menu_map, training_label

TEAM_NAMES = {0: "Blue", 1: "Orange"}
RESULT_LINGER = 45.0  # seconds to show "Won/Lost" before falling back to menus
SOLO_GRACE = 3.0  # a lobby must stay one-sided this long before we call it training
                  # (online matches can briefly report only you while others load)


@dataclass
class Match:
    guid: str = ""
    arena: str = ""
    time_left: int | None = None
    overtime: bool = False
    clock_at: float = 0.0  # wall time when time_left was observed
    scores: dict = field(default_factory=lambda: {0: 0, 1: 0})
    team_names: dict = field(default_factory=dict)
    team_sizes: dict = field(default_factory=lambda: {0: 0, 1: 0})
    me: dict | None = None  # local player's UpdateState entry
    my_team: int | None = None
    replay: bool = False
    paused: bool = False
    ended: bool = False
    winner: int | None = None
    ended_at: float = 0.0
    started_at: float = 0.0
    both_sides_seen: bool = False  # latched: opponents ever present => a real match
    one_sided_since: float | None = None


@dataclass
class Config:
    player_name: str = ""
    show_score: bool = True
    show_personal_stats: bool = True
    large_image: str = "rocketleague"
    large_text: str = "Rocket League"


class GameState:
    def __init__(self, cfg: Config | None = None) -> None:
        self.cfg = cfg or Config()
        self.running = False
        self.match: Match | None = None
        self.log_map = ""
        self.log_mode = ""
        self.log_since = 0.0
        self.session_start = 0.0
        self.stats_connected = False

    # ---------- inputs ----------
    def on_process(self, running: bool, now: float) -> None:
        if running and not self.running:
            self.session_start = now
        if not running:
            self.match, self.log_map, self.log_mode = None, "", ""
        self.running = running

    def on_stats_connection(self, connected: bool) -> None:
        self.stats_connected = connected
        if not connected and self.match and not self.match.ended:
            self.match = None  # stale; never show a frozen score

    def on_log_map(self, map_name: str, mode: str, now: float) -> None:
        self.log_map, self.log_mode, self.log_since = map_name, mode.lower(), now
        if is_menu_map(map_name) and self.match and not self.match.ended:
            self.match = None  # left the match (e.g. quit / disconnect without MatchDestroyed)

    def on_event(self, name: str, data: dict, now: float) -> None:
        guid = str(data.get("MatchGuid") or "")
        if name in ("MatchCreated", "MatchInitialized"):
            if not self.match or self.match.ended or (guid and guid != self.match.guid):
                self.match = Match(guid=guid, started_at=now)
            return
        if name == "MatchDestroyed":
            if self.match and self.match.ended:
                return  # let the result linger
            self.match = None
            return

        m = self._ensure_match(guid, now)
        if name == "UpdateState":
            self._apply_update(m, data, now)
        elif name == "ClockUpdatedSeconds":
            self._set_clock(m, data.get("TimeSeconds"), data.get("bOvertime"), now)
        elif name == "GoalScored":
            scorer = data.get("Scorer") or {}
            t = scorer.get("TeamNum")
            if isinstance(t, int) and t in m.scores:
                m.scores[t] += 1  # UpdateState will correct this if it disagrees
        elif name in ("GoalReplayStart",):
            m.replay = True
        elif name in ("GoalReplayEnd", "RoundStarted", "CountdownBegin"):
            m.replay = False
        elif name == "MatchPaused":
            m.paused = True
        elif name == "MatchUnpaused":
            m.paused = False
        elif name == "MatchEnded":
            m.ended, m.ended_at = True, now
            w = data.get("WinnerTeamNum")
            m.winner = w if isinstance(w, int) and w in (0, 1) else None

    # ---------- helpers ----------
    def _ensure_match(self, guid: str, now: float) -> Match:
        # Late attach (we started mid-match) or new match without MatchCreated.
        if self.match is None or (guid and self.match.guid and guid != self.match.guid):
            self.match = Match(guid=guid, started_at=now)
        if guid and not self.match.guid:
            self.match.guid = guid
        return self.match

    def _set_clock(self, m: Match, secs, ot, now: float) -> None:
        if isinstance(secs, (int, float)):
            m.time_left, m.clock_at = int(secs), now
        if isinstance(ot, bool):
            m.overtime = ot

    def _apply_update(self, m: Match, data: dict, now: float) -> None:
        game = data.get("Game") or {}
        if game.get("Arena"):
            m.arena = game["Arena"]
        self._set_clock(m, game.get("TimeSeconds"), game.get("bOvertime"), now)
        if isinstance(game.get("bReplay"), bool):
            m.replay = game["bReplay"]
        for t in game.get("Teams") or []:
            n = t.get("TeamNum")
            if n in (0, 1):
                if isinstance(t.get("Score"), int):
                    m.scores[n] = t["Score"]
                if t.get("Name"):
                    m.team_names[n] = t["Name"]

        players = data.get("Players") or []
        if players:
            sizes = {0: 0, 1: 0}
            for p in players:
                if p.get("TeamNum") in sizes:
                    sizes[p["TeamNum"]] += 1
            m.team_sizes = sizes
            if sizes[0] and sizes[1]:
                m.both_sides_seen, m.one_sided_since = True, None
            elif m.one_sided_since is None:
                m.one_sided_since = now
            me = self._find_me(m, players, game)
            if me:
                m.me, m.my_team = me, me.get("TeamNum")

    def _find_me(self, m: Match, players: list, game: dict) -> dict | None:
        want = self.cfg.player_name.strip().lower()
        if want:
            for p in players:
                if str(p.get("Name", "")).lower() == want:
                    return p
            return None
        # No name configured: lock onto the first camera target we see while
        # we have a car (i.e. playing, not spectating someone after a demo).
        if m.me:
            key = m.me.get("PrimaryId") or m.me.get("Name")
            for p in players:
                if (p.get("PrimaryId") or p.get("Name")) == key:
                    return p
        tgt = game.get("Target") if game.get("bHasTarget") else None
        if tgt:
            for p in players:
                if p.get("Name") == tgt.get("Name") and p.get("TeamNum") == tgt.get("TeamNum"):
                    return p
        return None

    # ---------- output ----------
    def activity(self, now: float) -> dict | None:
        if not self.running:
            return None
        assets = {"large_image": self.cfg.large_image, "large_text": self.cfg.large_text}
        m = self.match

        if m and m.ended and now - m.ended_at > RESULT_LINGER:
            self.match = m = None

        if m:
            label = self._training_label(m, now)
            if label:
                return {"details": label, "state": arena_name(m.arena or self.log_map),
                        "timestamps": {"start": _ms(min(m.started_at, self.log_since or m.started_at))},
                        "assets": assets}
            if not m.both_sides_seen and m.one_sided_since is not None:
                # Inside the grace window: opponents may still be loading. Show
                # where we are, but no score or format until it's a real match.
                return {"details": "Loading in", "state": arena_name(m.arena or self.log_map),
                        "timestamps": {"start": _ms(m.started_at)}, "assets": assets}
            return self._match_activity(m, assets, now)

        mode = self.log_mode
        if self.log_map and not is_menu_map(self.log_map):
            label = training_label(mode)
            if label:
                return {"details": label, "state": arena_name(self.log_map),
                        "timestamps": {"start": _ms(self.log_since)}, "assets": assets}
            if mode == "replay":
                return {"details": "Watching a replay",
                        "timestamps": {"start": _ms(self.session_start)}, "assets": assets}
        return {"details": "In menus", "timestamps": {"start": _ms(self.session_start)}, "assets": assets}

    def _training_label(self, m: Match, now: float) -> str | None:
        """Freeplay / custom training also emit Stats API events. Tell them apart from matches.

        A training game info in Launch.log is definitive and wins outright: custom
        training packs can report players on both teams, so the player-count
        heuristic below is only a fallback when the log says nothing.
        """
        in_game_map = self.log_map and not is_menu_map(self.log_map)
        label = training_label(self.log_mode) if in_game_map else None
        if label:
            return label
        if m.both_sides_seen:
            return None
        if m.one_sided_since is not None and now - m.one_sided_since >= SOLO_GRACE:
            return "Training"  # nobody on the other team: freeplay, a pack, or a solo private lobby
        return None

    def _match_activity(self, m: Match, assets: dict, now: float) -> dict:
        # Only claim a format ("2v2") once both teams have players; a one-sided
        # lobby is either still loading or a solo lobby, never a "1v1".
        size = max(m.team_sizes.values()) if m.both_sides_seen else 0
        mode = MODES.get(self.log_mode, "")
        fmt = f"{size}v{size}" if size else ""
        details = " · ".join(x for x in (fmt, mode if mode and mode != "Soccar" else "", arena_name(m.arena)) if x) or "In a match"

        state = ""
        if self.cfg.show_score:
            if m.my_team in (0, 1):
                mine, theirs = m.scores[m.my_team], m.scores[1 - m.my_team]
                state = f"{TEAM_NAMES[m.my_team]} {mine} – {theirs}"
            else:
                state = f"Blue {m.scores[0]} – {m.scores[1]} Orange"

        act: dict = {"details": details, "assets": dict(assets)}
        if m.ended:
            if m.my_team in (0, 1) and m.winner is not None:
                res = "Won" if m.winner == m.my_team else "Lost"
            else:
                res = "Match over"
            act["state"] = f"{res} · {state}" if state else res
        else:
            tag = " (OT)" if m.overtime else (" · paused" if m.paused else "")
            act["state"] = (state + tag) if state else ("Overtime" if m.overtime else "Playing")
            act["timestamps"] = self._clock_timestamps(m, now)

        if self.cfg.show_personal_stats and m.me:
            p = m.me
            act["assets"]["small_image"] = "blue" if m.my_team == 0 else "orange"
            act["assets"]["small_text"] = (f"{p.get('Goals', 0)}G {p.get('Assists', 0)}A "
                                          f"{p.get('Saves', 0)}S · {p.get('Score', 0)} pts")
        return act

    @staticmethod
    def _clock_timestamps(m: Match, now: float) -> dict:
        if m.time_left is None or m.replay or m.paused:
            return {"start": _ms(m.started_at)}
        if m.overtime:  # in OT the game clock counts up
            return {"start": _ms(m.clock_at - m.time_left)}
        if m.time_left <= 0:
            # No running clock (freeplay, unlimited-time lobbies, or the instant the
            # match ends). A countdown to "now" renders as a frozen 0:00 on Discord.
            return {"start": _ms(m.started_at)}
        return {"end": _ms(m.clock_at + m.time_left)}


def _ms(t: float) -> int:
    return int(t * 1000)
