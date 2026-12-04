"""Bounded binary tailing with restart-safe complete-line cursors."""
import hashlib
import json
import os
import shutil
import time
from pathlib import Path


def backup_existing(path):
    path = Path(path)
    if path.exists():
        backup = path.with_name(path.name + f".bak.{time.time_ns()}")
        shutil.copy2(path, backup)
        return backup
    return None


DECODE_ORDER = ("utf-8", "cp936")
ENCODING_ALIASES = {"auto": "", "utf8": "utf-8", "utf-8": "utf-8", "gbk": "cp936",
                    "cp936": "cp936", "gb18030": "gb18030", "cp932": "cp932",
                    "shift_jis": "cp932", "sjis": "cp932"}


class LogTailer:
    def __init__(self, log_path, cursor_path, max_bytes=256 * 1024, encoding="auto"):
        self.path = Path(log_path)
        self.cursor_path = Path(cursor_path)
        self.max_bytes = max_bytes
        key = str(encoding or "auto").strip().lower()
        self.encoding = ENCODING_ALIASES.get(key, key)
        self.identity = None
        self.offset = 0
        self.checksum = ""
        self.skip_fragment = False
        self.pending = b""
        self.dropping = False
        self.last_error = "等待首次读取"
        try:
            state = json.loads(self.cursor_path.read_text(encoding="utf-8"))
            if state.get("path") == str(self.path):
                self.identity = state["identity"]
                self.offset = max(0, int(state["offset"]))
                self.checksum = state["checksum"]
                self.skip_fragment = bool(state.get("skip_fragment", False))
        except (OSError, ValueError, TypeError, KeyError):
            pass

    def start_at_end(self):
        """Explicit runtime cold-start boundary: ignore lines written while stopped."""
        self.identity = None
        self.pending = b""
        try:
            self.poll()
        except FileNotFoundError:
            pass

    @staticmethod
    def _fingerprint(handle, offset):
        handle.seek(max(0, offset - 128))
        return hashlib.sha256(handle.read(min(offset, 128))).hexdigest()

    def _save(self):
        state = dict(path=str(self.path), identity=self.identity, offset=self.offset,
                     checksum=self.checksum, skip_fragment=self.skip_fragment)
        self.cursor_path.parent.mkdir(parents=True, exist_ok=True)
        # Keep one previous cursor rather than creating one backup per second.
        if self.cursor_path.exists():
            previous = self.cursor_path.with_suffix(".json.bak")
            os.replace(self.cursor_path, previous)
        temporary = self.cursor_path.with_suffix(".json.tmp")
        backup_existing(temporary)
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(state, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.cursor_path)

    def decode_line(self, raw):
        """Decode one log line: fixed encoding when configured, else auto-detect.

        Minecraft on Windows writes UTF-8 on Java 18+ and the platform code page
        (GBK on zh-CN, Shift_JIS on ja-JP) on older runtimes, so a mixed order is
        tried per line and never raises.
        """
        raw = raw.rstrip(b"\r")
        if self.encoding:
            try:
                return raw.decode(self.encoding)
            except (UnicodeDecodeError, LookupError):
                pass
        for enc in DECODE_ORDER:
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")

    def poll(self):
        """Return decoded complete lines; no read exceeds the configured budget."""
        with self.path.open("rb") as handle:
            stat = os.fstat(handle.fileno())
            identity = [stat.st_dev, stat.st_ino]
            initial = self.identity is None
            reset = (not initial and (identity != self.identity or stat.st_size < self.offset
                     or self._fingerprint(handle, self.offset) != self.checksum))
            if initial or reset:
                self.identity = identity
                self.offset = stat.st_size if initial else 0
                self.pending = b""
                self.dropping = False
                if initial and self.offset:
                    handle.seek(self.offset - 1)
                    self.skip_fragment = handle.read(1) != b"\n"
                else:
                    self.skip_fragment = False
                self.checksum = self._fingerprint(handle, self.offset)
                self._save()
            handle.seek(self.offset + len(self.pending))
            chunk = handle.read(self.max_bytes)
            data = self.pending + chunk
            end = data.rfind(b"\n") + 1
            lines = []
            if end:
                raw_lines = data[:end].split(b"\n")[:-1]
                if self.skip_fragment or self.dropping:
                    raw_lines = raw_lines[1:]
                    self.skip_fragment = self.dropping = False
                for raw in raw_lines:
                    lines.append(self.decode_line(raw))
                self.offset += end
            self.pending = data[end:]
            # Bound memory even for corrupt logs containing no newline.
            if len(self.pending) > self.max_bytes:
                self.offset += len(self.pending)
                self.pending = b""
                self.skip_fragment = self.dropping = True
                end = 1
            if end:
                self.checksum = self._fingerprint(handle, self.offset)
                self._save()
            self.last_error = ""
            return lines
