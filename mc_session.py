"""Provision and feed the internal Minecraft session ``mc:gm:server``.

Inbound player lines become ordinary IM messages in that session, so memory
injection, session merging and tools all behave exactly as they do for a QQ
session. The outbound side is rendered by the plugin (RCON tellraw).
"""
from __future__ import annotations

import time
import uuid

SID = "mc:gm:server"
GROUP_ID = "server"
GROUP_NAME = "生电服"
DEFAULT_IDENTITY_PREFIX = "mc:"


def identity_map(config):
    """Map lower-cased player names to chat identities from 游戏名=QQ号 rows.

    ``*=QQ号`` sets the fallback identity; ``default_identity`` wins over it.
    """
    mapping = {}
    star_default = ""
    for item in config.get("player_identities") or []:
        text = str(item or "").strip()
        if not text or "=" not in text:
            continue
        name, _, uid = text.partition("=")
        name, uid = name.strip(), uid.strip()
        if not name or not uid:
            continue
        if name == "*":
            star_default = uid
        else:
            mapping[name.casefold()] = uid
    default = str(config.get("default_identity") or "").strip() or star_default
    if default:
        mapping["*"] = default
    return mapping


def identity_for(config, player):
    """Chat identity for one player: explicit mapping, fallback, else ``mc:<name>``."""
    name = str(player or "").strip()
    mapping = identity_map(config)
    return mapping.get(name.casefold()) or mapping.get("*") or (DEFAULT_IDENTITY_PREFIX + name)


def chain_text(chain):
    """Concatenate the text of an outbound MessageChain (media is dropped)."""
    parts = []
    for element in chain or []:
        text = getattr(element, "text", None)
        if isinstance(text, str):
            parts.append(text)
    return " ".join(" ".join(parts).split())


async def ensure_session(ctx):
    """Create the dedicated session row if it does not exist yet."""
    await ctx.db.save_chat_session(
        SID,
        kind="im",
        title=GROUP_NAME,
        description="Minecraft 游戏内会话：日志聊天进、RCON tellraw 出",
        data={"mc": True},
    )


def build_event(ctx, config, player, text, *, monitor_id=None):
    """Build the IM event for one player line (no dispatch)."""
    from core.chat.message_elements import Text
    from core.chat.message_utils import KiraIMMessage, KiraMessageEvent, MessageChain
    from core.chat.session import Group, User

    adapter = ctx.adapter_mgr.get_adapter("mc")
    if adapter is None:
        raise RuntimeError("mc adapter is unavailable")
    now = int(time.time())
    return KiraMessageEvent(
        adapter=adapter.info, supported_elements=["text"], timestamp=now,
        message=KiraIMMessage(
            message_id=uuid.uuid4().hex, self_id="mc-server", timestamp=now,
            sender=User(user_id="mc:log-monitor" if monitor_id else identity_for(config, player),
                        nickname="服务器日志监控" if monitor_id else player),
            group=Group(group_id=GROUP_ID, group_name=GROUP_NAME),
            chain=MessageChain([Text(text)]),
            is_mentioned=True,
            extra=({"mc": True, "mc_monitor_id": monitor_id, "untrusted_log": True}
                   if monitor_id else {"mc": True, "mc_player": player}),
        ),
    )


async def inject(ctx, config, player, text, flush=True, *, monitor_id=None):
    """Queue one player line into the session.

    ``flush=False`` only buffers it, so ordinary chatter becomes context for the
    next wake-up without calling the AI every line.
    """
    event = build_event(ctx, config, player, text, monitor_id=monitor_id)
    # Batching preserves this session verbatim; it does not resolve routing.
    event.session = await ctx.session_mgr.resolve_session(SID)
    buffer = ctx.get_buffer(SID)
    async with buffer.lock:
        def is_log(item):
            return (getattr(item.message, "extra", None) or {}).get("mc_monitor_id") == "log"

        if monitor_id == "log":
            # Across all POSTs, logs occupy at most eight slots. Evict only logs;
            # a full player/alert buffer rejects new context instead of losing chat.
            logs = [item for item in buffer.buffer if is_log(item)]
            if len(logs) >= 8:
                buffer.buffer.remove(logs[0])
            if buffer.get_length() >= 50:
                logs = [item for item in buffer.buffer if is_log(item)]
                if not logs:
                    return False
                buffer.buffer.remove(logs[0])
        elif buffer.get_length() >= 50:
            logs = [item for item in buffer.buffer if is_log(item)]
            if logs:
                buffer.buffer.remove(logs[0])
        buffer.add(event)
        if buffer.get_length() > 50:
            buffer.pop(buffer.get_length() - 50)
    if not flush:
        return True
    return await ctx.flush_session_messages(
        SID, filter_fn=(lambda item: (item.message.extra or {}).get("mc_monitor_id") == monitor_id)
        if monitor_id else None)
