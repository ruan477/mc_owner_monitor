"""Standard-library Source RCON. Never retry commands after an ambiguous send."""
import socket
import struct
import time


class RconError(Exception):
    pass


class RconClient:
    def __init__(self, host="127.0.0.1", port=25575, password="", timeout=5, socket_factory=None):
        self.host, self.port, self.password = host, port, password
        self.timeout = max(0.1, float(timeout))
        self.socket_factory = socket_factory or socket.create_connection
        self.sock = None
        self.request_id = 0

    def _next_id(self):
        self.request_id = self.request_id % 2147483646 + 1
        return self.request_id

    @staticmethod
    def pack(rid, kind, text):
        if "\x00" in text:
            raise ValueError("NUL is not allowed")
        body = struct.pack("<ii", rid, kind) + text.encode("utf-8") + b"\x00\x00"
        if len(body) > 4096:
            raise ValueError("RCON request exceeds 4096 bytes")
        return struct.pack("<i", len(body)) + body

    def _read(self, size):
        data = bytearray()
        while len(data) < size:
            self.sock.settimeout(max(0.001, self.deadline - time.monotonic()))
            if time.monotonic() >= self.deadline:
                raise TimeoutError("RCON response deadline exceeded")
            chunk = self.sock.recv(size - len(data))
            if not chunk:
                raise RconError("RCON disconnected")
            data.extend(chunk)
        return bytes(data)

    def _packet(self):
        length = struct.unpack("<i", self._read(4))[0]
        if not 10 <= length <= 4 * 1024 * 1024:
            raise RconError("Invalid RCON packet length")
        body = self._read(length)
        if body[-2:] != b"\x00\x00":
            raise RconError("Invalid RCON terminator")
        rid, kind = struct.unpack("<ii", body[:8])
        return rid, kind, body[8:-2].decode("utf-8", "replace")

    def connect(self):
        self.close()
        try:
            self.sock = self.socket_factory((self.host, self.port), timeout=self.timeout)
            self.deadline = time.monotonic() + self.timeout
            rid = self._next_id()
            self.sock.sendall(self.pack(rid, 3, self.password))
            for _ in range(3):
                received, kind, _ = self._packet()
                if received == -1:
                    raise RconError("RCON authentication rejected")
                if received == rid and kind == 2:
                    return self
            raise RconError("Missing RCON authentication response")
        except Exception:
            self.close()
            raise

    def execute(self, command):
        if not isinstance(command, str) or not command.strip() or any(c in command for c in "\r\n\x00"):
            raise ValueError("Expected a single RCON command")
        # Validate before connecting. Reconnect on the NEXT explicit request only.
        rid = self._next_id()
        packet = self.pack(rid, 2, command)
        if self.sock is None:
            self.connect()
        try:
            self.deadline = time.monotonic() + self.timeout
            self.sock.settimeout(self.timeout)
            self.sock.sendall(packet)
            received, kind, text = self._packet()
            if received != rid or kind != 0:
                raise RconError("Unexpected RCON response")
            return text
        except Exception:
            self.close()
            raise

    def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def __enter__(self):
        return self.connect()

    def __exit__(self, *exc):
        self.close()
