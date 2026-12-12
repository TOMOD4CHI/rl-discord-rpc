import json

from rlrpc import gamepaths
from rlrpc.logwatch import parse_line
from rlrpc.state import RESULT_LINGER, Config, GameState
from rlrpc.statsapi import StreamParser


def upd(t, b, o, ot=False, guid="G1", target="Me"):
    return {"MatchGuid": guid, "Players": [
        {"Name": "Me", "PrimaryId": "a", "TeamNum": 1, "Goals": 2, "Assists": 1, "Saves": 3, "Score": 400},
        {"Name": "X", "PrimaryId": "b", "TeamNum": 0},
    ], "Game": {"Teams": [{"TeamNum": 0, "Score": b}, {"TeamNum": 1, "Score": o}],
                "TimeSeconds": t, "bOvertime": ot, "Arena": "EuroStadium_Night_P",
                "bHasTarget": True, "Target": {"Name": target, "TeamNum": 1}}}


def test_parser_handles_concatenated_split_and_string_data():
    a = json.dumps({"Event": "A", "Data": json.dumps({"x": 1})})
    b = json.dumps({"Event": "B", "Data": {"y": 2}})
    stream = (a + b + "\n" + a).encode()
    p = StreamParser()
    got = p.feed(stream[:10]) + p.feed(stream[10:len(a) + 5]) + p.feed(stream[len(a) + 5:])
    assert got == [("A", {"x": 1}), ("B", {"y": 2}), ("A", {"x": 1})]


def test_parser_utf8_split_across_chunks():
    raw = json.dumps({"Event": "A", "Data": {"n": "Zoë"}}, ensure_ascii=False).encode()
    i = raw.index("ë".encode())
    p = StreamParser()
    assert p.feed(raw[: i + 1]) == [] and p.feed(raw[i + 1:]) == [("A", {"n": "Zoë"})]


def test_menu_then_match_then_result_then_menu():
    st = GameState(Config())
    st.on_process(True, 100)
    assert st.activity(101)["details"] == "In menus"
    st.on_event("MatchCreated", {"MatchGuid": "G1"}, 110)
    st.on_event("UpdateState", upd(200, 1, 2), 110)
    a = st.activity(110)
    assert a["details"] == "1v1 · Mannfield (Night)"
    assert a["state"] == "Orange 2 – 1"  # my team first
    assert a["timestamps"] == {"end": 310_000}
    assert a["assets"]["small_text"].startswith("2G 1A 3S")
    st.on_event("MatchEnded", {"MatchGuid": "G1", "WinnerTeamNum": 1}, 120)
    st.on_event("MatchDestroyed", {"MatchGuid": "G1"}, 121)
    assert st.activity(122)["state"] == "Won · Orange 2 – 1"
    assert st.activity(120 + RESULT_LINGER + 1)["details"] == "In menus"


def test_overtime_counts_up_and_late_attach():
    st = GameState()
    st.on_process(True, 0)
    st.on_event("UpdateState", upd(30, 1, 1, ot=True), 1000)  # no MatchCreated seen
    assert st.activity(1000)["timestamps"] == {"start": 970_000}
    assert "(OT)" in st.activity(1000)["state"]


def test_configured_name_wins_over_target_and_no_me_shows_neutral_score():
    st = GameState(Config(player_name="nobody"))
    st.on_process(True, 0)
    st.on_event("UpdateState", upd(100, 3, 0), 1)
    a = st.activity(1)
    assert a["state"] == "Blue 3 – 0 Orange" and "small_text" not in a["assets"]


def test_stats_disconnect_drops_stale_match_and_game_close_clears():
    st = GameState()
    st.on_process(True, 0)
    st.on_event("UpdateState", upd(100, 0, 0), 1)
    st.on_stats_connection(False)
    assert st.activity(2)["details"] == "In menus"
    st.on_process(False, 3)
    assert st.activity(3) is None


def test_log_fills_training_and_menu_resets_match():
    st = GameState()
    st.on_process(True, 0)
    st.on_log_map(*parse_line("[0012.34] Log: LoadMap: Park_P?Game=TAGame.GameInfo_Tutorial_TA?Freeplay"), 1)
    assert st.activity(1)["details"] == "Free Play"
    st.on_event("UpdateState", upd(100, 0, 0), 2)
    st.on_log_map("MENU_Main_p", "", 3)
    assert st.activity(3)["details"] == "In menus"


def test_ini_enable(tmp_path):
    d = tmp_path / "TAGame" / "Config"
    d.mkdir(parents=True)
    ini = d / "DefaultStatsAPI.ini"
    ini.write_text("[TAGame.MatchStatsExporter_TA]\nPort=49200\nPacketSendRate=0\n")
    port, changed = gamepaths.ensure_stats_api_enabled(str(tmp_path), 10)
    assert (port, changed) == (49200, True)
    assert "PacketSendRate=10" in ini.read_text()
    assert gamepaths.ensure_stats_api_enabled(str(tmp_path), 10) == (49200, False)


def solo(arena="Stadium_P"):
    return {"Players": [{"Name": "Me", "PrimaryId": "a", "TeamNum": 0, "Score": 0}],
            "Game": {"Teams": [{"TeamNum": 0, "Score": 0}, {"TeamNum": 1, "Score": 0}],
                     "TimeSeconds": 300, "Arena": arena, "bHasTarget": True,
                     "Target": {"Name": "Me", "TeamNum": 0}}}


def test_freeplay_via_stats_api_is_not_a_1v1_scoreboard():
    st = GameState()
    st.on_process(True, 0)
    st.on_event("MatchCreated", {}, 10)
    st.on_event("UpdateState", solo(), 10)
    st.on_event("UpdateState", solo(), 14)
    a = st.activity(14)
    assert a["details"] == "Training" and a["state"] == "DFH Stadium"
    assert "1v1" not in str(a) and "small_text" not in a["assets"] and a["timestamps"] == {"start": 10_000}


def test_log_label_wins_for_custom_training_and_freeplay():
    for line, label in [
        ("Log: LoadMap: Park_P?Game=TAGame.GameInfo_Tutorial_TA?Freeplay", "Free Play"),
        # verbatim from a real Launch.log
        ("[0050.35] Log: LoadMap: Park_P?Game=TAGame.GameInfo_Soccar_TA?GameTags=Freeplay", "Free Play"),
        ("Log: LoadMap: Park_P?Game=TAGame.GameInfo_TrainingEditor_TA", "Custom Training"),
        # verbatim from a real Launch.log (map swapped to Park_P for the shared assertion)
        (r"[0280.98] Log: LoadMap: Park_P?Game=TAGame.GameInfo_TrainingEditor_TA?Offline?LoadSave=Downloaded\Temp(1)?Playtest", "Custom Training"),
        ("Log: LoadMap: Park_P?Game=TAGame.GameInfo_GameEditor_Training_TA", "Custom Training"),
    ]:
        st = GameState()
        st.on_process(True, 0)
        st.on_log_map(*parse_line(line), 5)
        st.on_event("UpdateState", solo("Park_P"), 6)
        a = st.activity(6)  # no grace needed when the log already says training
        assert (a["details"], a["state"]) == (label, "Beckwith Park"), line


def test_real_match_with_slow_loading_opponents_never_shows_training():
    st = GameState()
    st.on_process(True, 0)
    st.on_event("UpdateState", solo(), 10)
    a = st.activity(11)  # within grace: neither training nor a fake 1v1 scoreboard
    assert a["details"] == "Loading in" and "state" in a and "–" not in a["state"]
    st.on_event("UpdateState", upd(290, 0, 0), 12)
    st.on_event("UpdateState", solo(), 20)  # e.g. opponent left mid-match
    assert st.activity(30)["details"] != "Training"


def test_soccar_map_without_freeplay_tag_is_not_freeplay():
    assert parse_line("Log: LoadMap: Stadium_P?Game=TAGame.GameInfo_Soccar_TA?GameTags=BotsMedium") == ("Stadium_P", "soccar")
    assert parse_line("Log: LoadMap: TrainStation_Night_P?Game=TAGame.GameInfo_TrainingEditor_TA")[1] == "trainingeditor"


def test_zero_clock_shows_elapsed_not_frozen_countdown():
    st = GameState()
    st.on_process(True, 0)
    st.on_event("MatchCreated", {}, 100)
    st.on_event("UpdateState", upd(0, 0, 0), 100)  # both teams, clock at 0 (unlimited time)
    st.on_event("UpdateState", upd(0, 0, 0), 160)
    assert st.activity(160)["timestamps"] == {"start": 100_000}


def test_custom_training_with_players_on_both_teams_stays_training():
    st = GameState()
    st.on_process(True, 0)
    st.on_log_map(*parse_line(r"[0280.98] Log: LoadMap: cs_p?Game=TAGame.GameInfo_TrainingEditor_TA?Offline?LoadSave=Downloaded\Temp(1)?Playtest"), 5)
    st.on_event("UpdateState", upd(0, 0, 0), 6)  # Stats API reports someone on each team
    a = st.activity(6)
    assert a["details"] == "Custom Training" and "–" not in a["state"] and "small_text" not in a["assets"]
    st.on_log_map("MENU_Main_p", "", 20)  # back to menus: a following real match is a match again
    st.on_event("UpdateState", upd(290, 1, 0), 30)
    assert st.activity(30)["details"].startswith("1v1")
