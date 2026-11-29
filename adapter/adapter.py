"""Internal `mc` adapter backing the Minecraft session ``mc:gm:server``.

The adapter is not a chat platform. It exists so the game session is a normal
KiraAI session (memory, session-merge context, tools all apply), while its
inbound lines come from the server log and its outbound chains are rendered by
the plugin runtime (RCON tellraw) instead of a chat platform.
"""
from __future__ import annotations

import asyncio

from core.adapter.access import ListAccessPolicy
from core.adapter.base import AdapterTargetId, BaseAdapter
from core.adapter.capabilities import IMCapability
from core.adapter.message_format_metadata import MessageFormatMetadata
from core.chat.message_utils import KiraIMSentResult, MessageChain

try:  # production: loaded as ``plugins.<plugin>.adapter.__kira_adapter__``
    from ..channel import emit_outbound
except ImportError:  # standalone import of this file
    from channel import emit_outbound

NAME = "mc"


class McIMCapability(IMCapability):
    """Text-only session; outbound chains are rendered by the plugin runtime."""

    _SUPPORTED_ELEMENTS = ["text"]

    async def get_message_metadata(self) -> MessageFormatMetadata:
        return MessageFormatMetadata(self._supported_elements)

    async def send_direct_message(
        self, user_id: AdapterTargetId, message: MessageChain,
    ) -> KiraIMSentResult:
        await emit_outbound(f"{NAME}:dm:{user_id}", message)
        return KiraIMSentResult(ok=True)

    async def send_group_message(
        self, group_id: AdapterTargetId, message: MessageChain,
    ) -> KiraIMSentResult:
        await emit_outbound(f"{NAME}:gm:{group_id}", message)
        return KiraIMSentResult(ok=True)


class McAdapter(BaseAdapter):
    """One long-lived adapter instance owned by the mc_owner_monitor plugin."""

    NAME = NAME

    def __init__(self, ctx):
        super().__init__(ctx)
        self._stopped = asyncio.Event()
        self.register_capability(IMCapability, McIMCapability(self))
        self.access.set_policy(
            capability_type=IMCapability,
            permission="im.direct.receive",
            policy=ListAccessPolicy.from_lists("deny_list", deny_list=[]),
        )

    async def start(self) -> None:
        await self._stopped.wait()

    async def stop(self) -> None:
        self._stopped.set()

    def get_client(self):
        return None

    async def send_direct_message(
        self, user_id: AdapterTargetId, send_message_obj: MessageChain,
    ) -> KiraIMSentResult:
        """Compatibility wrapper; prefer the IM capability directly."""
        return await self.get_capability(IMCapability).send_direct_message(user_id, send_message_obj)

    async def send_group_message(
        self, group_id: AdapterTargetId, send_message_obj: MessageChain,
    ) -> KiraIMSentResult:
        """Compatibility wrapper; prefer the IM capability directly."""
        return await self.get_capability(IMCapability).send_group_message(group_id, send_message_obj)
