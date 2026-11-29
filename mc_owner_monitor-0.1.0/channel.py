"""Outbound bridge from the internal `mc` adapter to the plugin runtime."""
from __future__ import annotations

from typing import Any, Awaitable, Callable

OutboundSink = Callable[[str, Any], Awaitable[None]]

_sink: OutboundSink | None = None


def set_outbound_sink(sink: OutboundSink | None) -> None:
    """Install (or clear) the callback that delivers agent output to the game."""
    global _sink
    _sink = sink


async def emit_outbound(sid: str, chain: Any) -> None:
    """Forward one outbound chain; silently drop when the plugin is not wired."""
    sink = _sink
    if sink is None:
        return
    await sink(sid, chain)
