"""Fake Rocket League Stats API server for testing without the game.

python tools/fake_rl.py [port]   -> plays a short 2v2 match on loop, in the
same back-to-back JSON framing the real client uses (Data as a JSON string).
"""
import asyncio
import json
import sys


def env(event, data, as_string=True):
    return json.dumps({"Event": event, "Data": json.dumps(data) if as_string else data}).encode()


def update(t, blue, orange, ot=False, replay=False):
    players = [
        {"Name": "You", "PrimaryId": "Steam|1|0", "TeamNum": 0, "Score": 120 + 100 * blue, "Goals": blue, "Assists": 0, "Saves": 1},
        {"Name": "Mate", "PrimaryId": "Epic|2|0", "TeamNum": 0, "Score": 90, "Goals": 0, "Assists": blue, "Saves": 0},
        {"Name": "Opp1", "PrimaryId": "Epic|3|0", "TeamNum": 1, "Score": 80, "Goals": orange, "Assists": 0, "Saves": 2},
        {"Name": "Opp2", "PrimaryId": "PS4|4|0", "TeamNum": 1, "Score": 60, "Goals": 0, "Assists": 0, "Saves": 0},
    ]
    return env("UpdateState", {
        "MatchGuid": "FAKE-GUID",
        "Players": players,
        "Game": {"Teams": [{"Name": "Blue", "TeamNum": 0, "Score": blue}, {"Name": "Orange", "TeamNum": 1, "Score": orange}],
                 "TimeSeconds": t, "bOvertime": ot, "bReplay": replay, "bHasWinner": False,
                 "Arena": "Stadium_P", "bHasTarget": True, "Target": {"Name": "You", "Shortcut": 1, "TeamNum": 0}},
    })


async def handle(_r, w):
    try:
        while True:
            w.write(env("MatchCreated", {"MatchGuid": "FAKE-GUID"}))
            blue = orange = 0
            for t in range(300, 0, -15):
                if t == 240:
                    blue += 1
                    w.write(env("GoalScored", {"MatchGuid": "FAKE-GUID", "Scorer": {"Name": "You", "TeamNum": 0}}, as_string=False))
                if t == 150:
                    orange += 1
                # split one packet mid-object to exercise the stream parser
                pkt = update(t, blue, orange)
                w.write(pkt[:37]); await w.drain(); await asyncio.sleep(0.05); w.write(pkt[37:])
                await w.drain()
                await asyncio.sleep(1)
            w.write(env("MatchEnded", {"MatchGuid": "FAKE-GUID", "WinnerTeamNum": 0}))
            await w.drain()
            await asyncio.sleep(5)
            w.write(env("MatchDestroyed", {"MatchGuid": "FAKE-GUID"}))
            await asyncio.sleep(5)
    except (ConnectionError, OSError):
        pass


async def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 49123
    srv = await asyncio.start_server(handle, "127.0.0.1", port)
    print(f"fake Stats API on 127.0.0.1:{port}")
    async with srv:
        await srv.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
