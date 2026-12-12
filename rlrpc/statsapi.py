"""Client for Rocket League's official local Stats API.

The game (when PacketSendRate > 0 in its StatsAPI ini) listens on localhost
(default TCP 49123) and streams JSON objects back-to-back with no delimiter:
    {"Event": "UpdateState", "Data": {...}}{"Event": "GoalScored", "Data": "..."}
`Data` is sometimes a JSON-encoded string rather than an object, so we
normalise it. This is an official, EAC-sanctioned interface: no game memory
is read, no code is injected.
"""
from __future__ import annotations

import asyncio
import codecs
import json
import logging
from typing import AsyncIterator, Tuple

log = logging.getLogger(__name__)

_decoder = json.JSONDecoder()


class StreamParser:
    """Incrementally splits a byte stream into concatenated JSON envelopes."""

    def __init__(self) -> None:
        self._utf8 = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._buf = ""

    def feed(self, chunk: bytes) -> list[Tuple[str, dict]]:
        self._buf += self._utf8.decode(chunk)
        out: list[Tuple[str, dict]] = []
        while True:
            self._buf = self._buf.lstrip()
            if not self._buf:
                break
            try:
                obj, end = _decoder.raw_decode(self._buf)
            except json.JSONDecodeError:
                # Incomplete object: wait for more bytes. Guard against a
                # corrupt stream growing the buffer forever.
                if len(self._buf) > 4 * 1024 * 1024:
                    log.warning("Stats API buffer overflow; resyncing")
                    nxt = self._buf.find('{"Event"', 1)
                    self._buf = self._buf[nxt:] if nxt > 0 else ""
                    continue
                break
            self._buf = self._buf[end:]
            env = _normalise(obj)
            if env:
                out.append(env)
        return out


def _normalise(obj) -> Tuple[str, dict] | None:
    if not isinstance(obj, dict):
        return None
    name = obj.get("Event") or obj.get("event")
    data = obj.get("Data", obj.get("data", {}))
    if isinstance(data, str):
        try:
            data = json.loads(data) if data else {}
        except json.JSONDecodeError:
            data = {}
    if not isinstance(name, str) or not isinstance(data, dict):
        return None
    return name, data


async def stream_events(host: str, port: int) -> AsyncIterator[Tuple[str, dict]]:
    """Yield (event, data) until the connection drops. Raises OSError on connect failure."""
    reader, writer = await asyncio.open_connection(host, port)
    log.info("Connected to Stats API at %s:%d", host, port)
    parser = StreamParser()
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                return
            for env in parser.feed(chunk):
                yield env
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
