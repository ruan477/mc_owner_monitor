"""HTTP intake for the in-server ``mc-pusher`` mod.

The mod lives inside Minecraft and posts the instant a tick stalls, so the
plugin stops inferring stalls from log text: the event source pushes to us.
Loopback only - never bind this to a public interface.
"""

import json

from aiohttp import web


class PusherServer:
    def __init__(self, handler, log_handler=None, host="127.0.0.1", port=25599, log=None):
        self.handler = handler
        self.log_handler = log_handler
        self.host = host
        self.port = int(port)
        self.log = log
        self._runner = None

    async def _handle(self, request):
        try:
            payload = await request.json()
        except (json.JSONDecodeError, ValueError, TypeError):
            return web.json_response({"ok": False, "error": "invalid json"}, status=400)
        if not isinstance(payload, dict):
            return web.json_response({"ok": False, "error": "invalid payload"}, status=400)
        try:
            await self.handler(payload)
        except Exception:
            if self.log:
                self.log.exception("[mc_owner_monitor] pusher handler failed")
            return web.json_response({"ok": False}, status=500)
        return web.json_response({"ok": True})

    async def _handle_log(self, request):
        """A batch of raw server log lines, already stamped by the mod."""
        if self.log_handler is None:
            return web.json_response({"ok": True, "skipped": True})
        try:
            payload = await request.json()
        except (json.JSONDecodeError, ValueError, TypeError):
            return web.json_response({"ok": False, "error": "invalid json"}, status=400)
        raw = payload.get("lines") if isinstance(payload, dict) else None
        if not isinstance(raw, list):
            return web.json_response({"ok": False, "error": "invalid payload"}, status=400)
        lines = [str(item) for item in raw[:500] if isinstance(item, (str, int, float))]
        try:
            await self.log_handler(lines)
        except Exception:
            if self.log:
                self.log.exception("[mc_owner_monitor] pusher log batch failed")
            return web.json_response({"ok": False}, status=500)
        return web.json_response({"ok": True, "count": len(lines)})

    async def _health(self, request):
        return web.json_response({"ok": True})

    async def start(self):
        if self._runner is not None:
            raise RuntimeError("PusherServer already started")
        app = web.Application()
        app.router.add_post("/event", self._handle)
        app.router.add_post("/log", self._handle_log)
        app.router.add_get("/health", self._health)
        self._runner = web.AppRunner(app, access_log=None)
        try:
            await self._runner.setup()
            site = web.TCPSite(self._runner, self.host, self.port)
            await site.start()
        except BaseException:
            await self.stop()
            raise
        if self.log:
            self.log.info("[mc_owner_monitor] pusher listening on http://%s:%s/event", self.host, self.port)

    async def stop(self):
        runner, self._runner = self._runner, None
        if runner is not None:
            try:
                await runner.cleanup()
            except Exception:
                if self.log:
                    self.log.exception("[mc_owner_monitor] pusher cleanup failed")
