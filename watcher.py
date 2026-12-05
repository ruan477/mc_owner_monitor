"""Filesystem-driven wakeups for the log tailer.

Minecraft never pushes anything out of the server process; ``latest.log`` is the
only channel it writes to. The adapter's inbound lines come from that same file,
so the closest thing to a passive listener is to let the OS tell us the instant
it changes, instead of asking once a second.
"""

import asyncio
import os

try:  # Windows kernel notifications; absent on other platforms.
    import win32con
    import win32event
    import win32file
    HAS_WIN32 = True
except Exception:  # pragma: no cover - depends on host
    HAS_WIN32 = False


class FileChangeWaiter:
    """Block a worker thread until the directory behind ``path`` changes."""

    def __init__(self, path, timeout_ms=30000):
        self.path = os.fspath(path)
        self.timeout_ms = max(1000, int(timeout_ms))
        self._handle = None
        self._closed = False

    def _ensure(self):
        if not HAS_WIN32 or self._handle is not None or self._closed:
            return
        directory = os.path.dirname(os.path.abspath(self.path)) or "."
        flags = win32con.FILE_NOTIFY_CHANGE_SIZE | win32con.FILE_NOTIFY_CHANGE_LAST_WRITE
        self._handle = win32file.FindFirstChangeNotification(directory, False, flags)

    def _wait_blocking(self):
        if not HAS_WIN32 or self._closed:
            return False
        try:
            self._ensure()
        except Exception:
            return False
        if self._handle is None:
            return False
        try:
            result = win32event.WaitForSingleObject(self._handle, self.timeout_ms)
        except Exception:
            return False
        if result != win32event.WAIT_OBJECT_0:
            return False  # timeout: the caller still polls as a safety net
        try:
            win32file.FindNextChangeNotification(self._handle)
        except Exception:
            self.close()
        return True

    async def wait_change(self):
        """True when the file changed, False on timeout or unsupported host."""
        if not HAS_WIN32 or self._closed:
            await asyncio.sleep(0.2)
            return False
        try:
            return await asyncio.to_thread(self._wait_blocking)
        except Exception:
            await asyncio.sleep(0.2)
            return False

    def close(self):
        if self._closed:
            return
        self._closed = True
        handle, self._handle = self._handle, None
        if handle is not None:
            try:
                win32file.FindCloseChangeNotification(handle)
            except Exception:
                pass

    def __del__(self):  # pragma: no cover - best effort
        try:
            self.close()
        except Exception:
            pass
