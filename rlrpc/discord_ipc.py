"""Minimal blocking Discord RPC (IPC) client.

Frame format: <op:int32 LE><len:int32 LE><json>. op 0 = handshake, 1 = frame, 2 = close.
Windows uses \\\\?\\pipe\\discord-ipc-N, Linux/macOS a unix socket.
"""
from __future__ import annotations

import json
import os
import socket
import struct
import sys
import tempfile
import uuid


class DiscordError(Exception):
    pass


class DiscordIPC:
    def __init__(self, client_id: str) -> None:
        self.client_id = client_id
        self._pipe = None   # windows file handle
        self._sock = None   # unix socket

    @property
    def connected(self) -> bool:
        return self._pipe is not None or self._sock is not None

    def connect(self) -> None:
        last = None
        for i in range(10):
            try:
                if sys.platform == "win32":
                    self._pipe = open(rf"\\?\pipe\discord-ipc-{i}", "r+b", buffering=0)
                else:
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.settimeout(5)
                    s.connect(self._unix_path(i))
                    self._sock = s
                self._send(0, {"v": 1, "client_id": self.client_id})
                op, data = self._recv()
                if op == 2 or data.get("evt") == "ERROR":
                    raise DiscordError(f"handshake rejected: {data}")
                return
            except (OSError, DiscordError) as e:
                last = e
                self.close()
        raise DiscordError(f"Discord not reachable ({last})")

    @staticmethod
    def _unix_path(i: int) -> str:
        base = next((os.environ[k] for k in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP") if os.environ.get(k)),
                    tempfile.gettempdir())
        for sub in ("", "app/com.discordapp.Discord/", "snap.discord/"):  # flatpak/snap
            p = os.path.join(base, sub, f"discord-ipc-{i}")
            if os.path.exists(p):
                return p
        return os.path.join(base, f"discord-ipc-{i}")

    def set_activity(self, activity: dict | None) -> None:
        payload = {"cmd": "SET_ACTIVITY", "args": {"pid": os.getpid()}, "nonce": str(uuid.uuid4())}
        if activity is not None:
            payload["args"]["activity"] = activity
        self._send(1, payload)
        _, resp = self._recv()
        if resp.get("evt") == "ERROR":
            raise DiscordError(resp.get("data"))

    def close(self) -> None:
        for h in (self._pipe, self._sock):
            try:
                if h:
                    h.close()
            except OSError:
                pass
        self._pipe = self._sock = None

    # ---- framing ----
    def _send(self, op: int, obj: dict) -> None:
        body = json.dumps(obj, separators=(",", ":")).encode()
        frame = struct.pack("<ii", op, len(body)) + body
        if self._pipe:
            self._pipe.write(frame)
            self._pipe.flush()
        elif self._sock:
            self._sock.sendall(frame)
        else:
            raise DiscordError("not connected")

    def _read(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = self._pipe.read(n - len(buf)) if self._pipe else self._sock.recv(n - len(buf))
            if not chunk:
                raise DiscordError("connection closed")
            buf += chunk
        return buf

    def _recv(self) -> tuple[int, dict]:
        op, length = struct.unpack("<ii", self._read(8))
        return op, json.loads(self._read(length) or b"{}")
