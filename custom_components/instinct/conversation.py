"""Voice: an Assist conversation agent that relays requests to Instinct."""

from __future__ import annotations

from typing import Literal

from homeassistant.components import conversation
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import intent
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import InstinctConfigEntry
from .channels import ChannelError
from .const import CONF_ANNOUNCE_LATE, CONF_REPLY_WAIT, DEFAULT_REPLY_WAIT
from .entity import InstinctEntity

PARALLEL_UPDATES = 0

SENT_LATER = "I've sent that to Instinct. I'll tell you when it replies."
SENT_NO_ANNOUNCE = "I've sent that to Instinct. It will reply in your messages."


async def async_setup_entry(
    hass: HomeAssistant,
    entry: InstinctConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([InstinctConversationEntity(entry)])


class InstinctConversationEntity(
    InstinctEntity, conversation.ConversationEntity, conversation.AbstractConversationAgent
):
    """Pick this agent in a voice assistant to talk to Instinct by voice."""

    _attr_name = None

    def __init__(self, entry: InstinctConfigEntry) -> None:
        super().__init__(entry, "conversation")

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        conversation.async_set_agent(self.hass, self.entry, self)

    async def async_will_remove_from_hass(self) -> None:
        conversation.async_unset_agent(self.hass, self.entry)
        await super().async_will_remove_from_hass()

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        options = self.entry.options
        response = intent.IntentResponse(language=user_input.language)
        try:
            reply = await self.bridge.async_ask(
                user_input.text,
                float(options.get(CONF_REPLY_WAIT, DEFAULT_REPLY_WAIT)),
                device_id=user_input.device_id,
            )
        except ChannelError as err:
            response.async_set_error(
                intent.IntentResponseErrorCode.UNKNOWN,
                f"Sorry, I couldn't reach Instinct: {err}",
            )
            return conversation.ConversationResult(
                response=response, conversation_id=chat_log.conversation_id
            )

        if reply is None:
            reply = SENT_LATER if options.get(CONF_ANNOUNCE_LATE, True) else SENT_NO_ANNOUNCE

        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(agent_id=self.entity_id, content=reply)
        )
        response.async_set_speech(reply)
        return conversation.ConversationResult(
            response=response,
            conversation_id=chat_log.conversation_id,
            continue_conversation=reply.rstrip().endswith("?"),
        )
