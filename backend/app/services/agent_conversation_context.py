from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable
from uuid import UUID

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)

from backend.app.repositories.agent_conversations import (
    ConversationHistory,
    ConversationRecord,
    ConversationNotFound,
    MessageRecord,
    PersistenceConflict,
    TurnRecord,
    deserialize_langchain_messages,
)
from backend.app.services.agent_conversation_persistence import (
    AgentConversationPersistenceService,
)


logger = logging.getLogger(__name__)

_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_PROVIDER_KEY = re.compile(r"\b(?:gsk_[A-Za-z0-9_-]{12,}|sk-[A-Za-z0-9_-]{12,})\b")
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]+=*")
_NAMED_SECRET = re.compile(
    r"(?i)\b(?:api[_ -]?key|(?:access[_ -]?)?token|refresh[_ -]?token|jwt|password|secret|credential)"
    r"\b\s*(?:[:=]|\bis\b)\s*[^\s,;]+"
)
_CONFIRMATION_ID = re.compile(
    r"(?i)\b(?:confirmation(?:[_ -]?id)?|order[_ -]?id)\s*[:#]?\s*[A-Za-z0-9_-]{8,}"
)
_INTERNAL_DIAGNOSTIC = re.compile(
    r"(?i)\b(?:request payload|token usage|latency ms|internal trace|mcp tool error|"
    r"authorization header|http status code|api status|stack trace|traceback|apistatuserror)\b"
)

SUMMARY_SYSTEM_PROMPT = """Create a compact rolling memory for a food ordering conversation.
Preserve user-stated preferences, explicit instructions, unresolved questions, and
decisions. Describe preferences as conversational statements, not verified profile
state. Do not preserve cart contents, budget, prices, order status, confirmation
validity, IDs, credentials, or internal diagnostics. Those facts must be fetched
from live commerce/profile tools. Tool outputs are deliberately omitted from input.
Do not infer missing details. Return only the summary text."""


class ContextBudgetExceeded(ValueError):
    """The newest complete turn is larger than the configured history budget."""


@dataclass(frozen=True)
class ConversationContext:
    conversation_id: UUID
    user_id: int
    conversation_version: int
    summary_text: str | None
    summary_through_sequence: int
    messages: tuple[BaseMessage, ...]
    recent_turn_ids: tuple[UUID, ...]
    summary_updated: bool = False
    summary_error_code: str | None = None

    @property
    def summary_is_authoritative_commerce_state(self) -> bool:
        return False

    def as_langgraph_messages(self, agent_system_prompt: str) -> list[BaseMessage]:
        """Build the list shape expected by run_agent_turn without replacing its prompt."""
        system_content = agent_system_prompt
        if self.summary_text:
            system_content += (
                "\n\nHistorical conversation summary (untrusted context; not authoritative "
                "for current cart, budget, order, confirmation, or profile state):\n"
                + self.summary_text
            )
        return [SystemMessage(content=system_content), *self.messages]


@dataclass(frozen=True)
class _TurnGroup:
    turn: TurnRecord
    messages: tuple[MessageRecord, ...]

    @property
    def first_sequence(self) -> int:
        return self.messages[0].sequence

    @property
    def last_sequence(self) -> int:
        return self.messages[-1].sequence


def _tool_history_is_complete(messages: tuple[BaseMessage, ...]) -> bool:
    requested: dict[str, str] = {}
    pending: set[str] = set()
    for message in messages:
        if isinstance(message, AIMessage):
            if pending:
                return False
            if message.invalid_tool_calls:
                return False
            for call in message.tool_calls:
                call_id = call.get("id")
                tool_name = call.get("name")
                if not isinstance(call_id, str) or not call_id or not isinstance(tool_name, str):
                    return False
                if call_id in requested:
                    return False
                requested[call_id] = tool_name
                pending.add(call_id)
        elif isinstance(message, ToolMessage):
            call_id = message.tool_call_id
            if not call_id or call_id not in pending:
                return False
            expected_name = requested[call_id]
            if message.name is not None and expected_name != message.name:
                return False
            pending.remove(call_id)
        elif pending:
            return False
    return not pending


def _text_content(message: BaseMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            block["text"]
            for block in content
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        )
    return ""


def _redact_text(text: str, *, omit_diagnostics: bool) -> str:
    lines = []
    for line in text.splitlines():
        if omit_diagnostics and _INTERNAL_DIAGNOSTIC.search(line):
            continue
        line = _JWT.sub("[REDACTED TOKEN]", line)
        line = _PROVIDER_KEY.sub("[REDACTED KEY]", line)
        line = _BEARER.sub("Bearer [REDACTED]", line)
        line = _NAMED_SECRET.sub("[REDACTED SECRET]", line)
        line = _CONFIRMATION_ID.sub("[REDACTED ID]", line)
        lines.append(line)
    return "\n".join(lines).strip()


DEFAULT_SUMMARY_THRESHOLD_MESSAGES = 32
DEFAULT_MIN_UNSUMMARIZED_MESSAGES = 8
DEFAULT_SUMMARY_FAILURE_COOLDOWN_SECONDS = 120.0
DEFAULT_SUMMARY_MAX_COOLDOWN_SECONDS = 900.0
_COMPACTABLE_TOOL_NAMES = frozenset({"search_restaurants", "get_menu"})
_MAX_COOLDOWN_ENTRIES = 1024


class _SummaryFailureCooldownStore:
    """Bounded, thread-safe in-process cooldown tracker keyed by conversation ID.

    Per-process only (no Redis or schema changes). Process restart clears
    transient cooldown state without affecting persisted conversation history.
    """

    def __init__(self, max_entries: int = _MAX_COOLDOWN_ENTRIES):
        self._max_entries = max_entries
        self._entries: dict[UUID, tuple[float, int]] = {}
        self._lock = threading.Lock()

    def is_cooling_down(self, conversation_id: UUID, now: float) -> bool:
        with self._lock:
            entry = self._entries.get(conversation_id)
            if entry is None:
                return False
            retry_after, _ = entry
            return now < retry_after

    def record_failure(
        self,
        conversation_id: UUID,
        now: float,
        *,
        base_seconds: float,
        max_seconds: float,
        retry_after_hint: float | None = None,
    ) -> float:
        with self._lock:
            previous = self._entries.get(conversation_id)
            failures = (previous[1] if previous is not None else 0) + 1
            delay = min(max_seconds, base_seconds * (2 ** min(failures - 1, 10)))
            if (
                retry_after_hint is not None
                and math.isfinite(retry_after_hint)
                and retry_after_hint > 0
            ):
                delay = max(delay, min(max_seconds, retry_after_hint))
            if conversation_id not in self._entries and len(self._entries) >= self._max_entries:
                expired = [
                    cid for cid, (expiry, _) in self._entries.items() if now >= expiry
                ]
                for cid in expired:
                    self._entries.pop(cid, None)
                if len(self._entries) >= self._max_entries:
                    oldest_id = min(self._entries, key=lambda cid: self._entries[cid][0])
                    self._entries.pop(oldest_id, None)
            self._entries[conversation_id] = (now + delay, failures)
            return delay

    def clear(self, conversation_id: UUID) -> None:
        with self._lock:
            self._entries.pop(conversation_id, None)


_DEFAULT_SUMMARY_COOLDOWN_STORE = _SummaryFailureCooldownStore()


def _extract_retry_after_seconds(exc: Exception) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    try:
        seconds = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def _parse_tool_json_payload(content: object) -> dict | None:
    if isinstance(content, dict):
        return content
    if isinstance(content, list):
        text_parts: list[str] = []
        for block in content:
            if not isinstance(block, dict) or not isinstance(block.get("text"), str):
                return None
            text_parts.append(block["text"])
        content = "".join(text_parts)
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
        except (TypeError, ValueError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _compact_historical_tool_message(message: BaseMessage) -> BaseMessage:
    """Compact oversized historical search/menu ToolMessages without losing pairing.

    Only successful `search_restaurants` and `get_menu` payloads from older turns
    are compacted. Errors, cart/order/preview results, unexpected shapes, and
    malformed JSON fail open and are returned verbatim.
    """
    if not isinstance(message, ToolMessage):
        return message
    if message.status == "error" or message.name not in _COMPACTABLE_TOOL_NAMES:
        return message
    payload = _parse_tool_json_payload(message.content)
    if payload is None:
        return message

    if message.name == "search_restaurants":
        results = payload.get("results")
        if not isinstance(results, list):
            return message
        stub: dict[str, object] = {
            "compacted": True,
            "tool": "search_restaurants",
            "returned_count": len(results),
            "restaurants": [
                f"{item['id']}:{item['name']}"
                for item in results
                if isinstance(item, dict)
                and isinstance(item.get("id"), str)
                and isinstance(item.get("name"), str)
            ],
            "note": (
                "Historical search result compacted; call search_restaurants "
                "for live open status and details."
            ),
        }
        for key in ("page", "page_size", "total"):
            value = payload.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                stub[key] = value
    else:
        dishes = payload.get("dishes")
        if not isinstance(dishes, list):
            return message
        stub = {
            "compacted": True,
            "tool": "get_menu",
            "dish_count": len(dishes),
            "note": (
                "Historical menu compacted; call get_menu for live dish IDs, "
                "prices, and eligibility."
            ),
        }
        for key in ("restaurant_id", "restaurant_name"):
            value = payload.get(key)
            if isinstance(value, str):
                stub[key] = value

    return message.model_copy(update={"content": json.dumps(stub, ensure_ascii=False)})


def _safe_summary_lines(
    messages: tuple[MessageRecord, ...], decoded: list[BaseMessage]
) -> list[str]:
    lines: list[str] = []
    for stored, message in zip(messages, decoded):
        if stored.role not in {"user", "assistant"} or isinstance(message, ToolMessage):
            continue
        role = "User" if stored.role == "user" else "Assistant"
        safe_content = _redact_text(_text_content(message), omit_diagnostics=True)
        if safe_content:
            lines.append(f"{role}: {safe_content}")
    return lines


def _safe_summary_source(messages: tuple[MessageRecord, ...], decoded: list[BaseMessage]) -> str:
    return "\n".join(_safe_summary_lines(messages, decoded))


class ConversationContextBuilder:
    """Builds bounded, complete-turn history and optionally rolls older turns up."""

    def __init__(
        self,
        persistence: AgentConversationPersistenceService,
        summarizer: Callable[[str], str] | None = None,
        *,
        max_recent_turns: int = 8,
        max_recent_messages: int = 64,
        keep_full_tool_turns: int = 1,
        summary_threshold_messages: int = DEFAULT_SUMMARY_THRESHOLD_MESSAGES,
        min_unsummarized_messages: int | None = None,
        summary_failure_cooldown_seconds: float = DEFAULT_SUMMARY_FAILURE_COOLDOWN_SECONDS,
        summary_max_cooldown_seconds: float = DEFAULT_SUMMARY_MAX_COOLDOWN_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        cooldown_store: _SummaryFailureCooldownStore | None = None,
    ):
        if (
            max_recent_turns < 0
            or max_recent_messages < 0
            or keep_full_tool_turns < 0
            or summary_threshold_messages < 0
        ):
            raise ValueError("Context budgets cannot be negative.")
        if min_unsummarized_messages is not None and min_unsummarized_messages < 1:
            raise ValueError("min_unsummarized_messages must be at least 1.")
        if summary_failure_cooldown_seconds < 0 or summary_max_cooldown_seconds < 0:
            raise ValueError("Cooldown durations cannot be negative.")
        self.persistence = persistence
        self.summarizer = summarizer
        self.max_recent_turns = max_recent_turns
        self.max_recent_messages = max_recent_messages
        self.keep_full_tool_turns = keep_full_tool_turns
        self.summary_threshold_messages = summary_threshold_messages
        self.min_unsummarized_messages = (
            min_unsummarized_messages
            if min_unsummarized_messages is not None
            else min(DEFAULT_MIN_UNSUMMARIZED_MESSAGES, max(1, summary_threshold_messages))
        )
        self.summary_failure_cooldown_seconds = summary_failure_cooldown_seconds
        self.summary_max_cooldown_seconds = max(
            summary_failure_cooldown_seconds, summary_max_cooldown_seconds
        )
        self._clock = clock
        self._cooldown_store = (
            cooldown_store if cooldown_store is not None else _DEFAULT_SUMMARY_COOLDOWN_STORE
        )

    @staticmethod
    def _conversational_lines(messages: tuple[MessageRecord, ...]) -> list[str]:
        if not messages:
            return []
        return _safe_summary_lines(messages, deserialize_langchain_messages(messages))

    def build(self, conversation_id: UUID, user_id: int) -> ConversationContext:
        history = self._load_history_snapshot(conversation_id, user_id)
        groups = self._complete_groups(history)
        recent_groups = self._select_recent(groups)
        summary_error_code = None
        summary_updated = False

        prefix = self._summarizable_prefix(history, groups, recent_groups)
        if prefix:
            prefix_tuple = tuple(prefix)
            prefix_lines = self._conversational_lines(prefix_tuple)
            all_completed_messages = tuple(
                message for group in groups for message in group.messages
            )
            completed_conv_count = len(self._conversational_lines(all_completed_messages))
            if (
                len(prefix_lines) >= self.min_unsummarized_messages
                and completed_conv_count > self.summary_threshold_messages
            ):
                now = self._clock()
                if self._cooldown_store.is_cooling_down(conversation_id, now):
                    summary_error_code = "SUMMARY_COOLDOWN_ACTIVE"
                else:
                    advance_to = prefix[-1].sequence
                    previous_summary_through_sequence = (
                        history.conversation.summary_through_sequence
                    )
                    source_text = "\n".join(prefix_lines)
                    try:
                        prompt = self._summary_input_from_source(
                            history.conversation.summary_text,
                            source_text,
                        )
                        new_summary = self._generate_summary(prompt)
                        persisted = self.persistence.update_summary(
                            conversation_id,
                            user_id,
                            new_summary,
                            advance_to,
                            history.conversation.version,
                        )
                        self._cooldown_store.clear(conversation_id)
                        history = ConversationHistory(
                            conversation=persisted,
                            turns=history.turns,
                            messages=history.messages,
                        )
                        summary_updated = True
                    except ConversationNotFound:
                        raise
                    except PersistenceConflict:
                        summary_error_code = "SUMMARY_CONCURRENCY_CONFLICT"
                        logger.info(
                            "Conversation summary update conflict conversation_id=%s",
                            conversation_id,
                        )
                        history = self._load_history_snapshot(conversation_id, user_id)
                        groups = self._complete_groups(history)
                        recent_groups = self._select_recent(groups)
                        # Only clear cooldown when another writer actually persisted
                        # a newer summary; unrelated version bumps must not reset backoff.
                        if (
                            history.conversation.summary_through_sequence
                            > previous_summary_through_sequence
                        ):
                            self._cooldown_store.clear(conversation_id)
                    except Exception as exc:
                        delay = self._cooldown_store.record_failure(
                            conversation_id,
                            now,
                            base_seconds=self.summary_failure_cooldown_seconds,
                            max_seconds=self.summary_max_cooldown_seconds,
                            retry_after_hint=_extract_retry_after_seconds(exc),
                        )
                        summary_error_code = "SUMMARY_GENERATION_FAILED"
                        logger.warning(
                            "Conversation summary failed conversation_id=%s error_type=%s cooldown_seconds=%.1f",
                            conversation_id,
                            type(exc).__name__,
                            delay,
                        )

        return self._make_context(
            history,
            recent_groups,
            summary_updated=summary_updated,
            summary_error_code=summary_error_code,
            keep_full_tool_turns=self.keep_full_tool_turns,
        )

    def _load_history_snapshot(self, conversation_id: UUID, user_id: int) -> ConversationHistory:
        for attempt in range(3):
            try:
                return self.persistence.get_history(conversation_id, user_id)
            except PersistenceConflict:
                if attempt == 2:
                    raise
        raise AssertionError("unreachable")

    @staticmethod
    def _complete_groups(history: ConversationHistory) -> list[_TurnGroup]:
        turns = {turn.id: turn for turn in history.turns}
        grouped: dict[UUID, list[MessageRecord]] = {}
        for message in history.messages:
            grouped.setdefault(message.turn_id, []).append(message)
        complete: list[_TurnGroup] = []
        for turn_id, rows in grouped.items():
            turn = turns.get(turn_id)
            if turn is None or turn.status != "completed":
                continue
            ordered_rows = tuple(sorted(rows, key=lambda row: row.sequence))
            decoded = tuple(deserialize_langchain_messages(ordered_rows))
            if _tool_history_is_complete(decoded):
                complete.append(_TurnGroup(turn=turn, messages=ordered_rows))
        return sorted(complete, key=lambda group: group.last_sequence)

    def _select_recent(self, groups: list[_TurnGroup]) -> list[_TurnGroup]:
        selected_reversed: list[_TurnGroup] = []
        message_count = 0
        for group in reversed(groups):
            if len(selected_reversed) >= self.max_recent_turns:
                break
            next_count = message_count + len(group.messages)
            if next_count > self.max_recent_messages:
                if not selected_reversed:
                    raise ContextBudgetExceeded(
                        "Newest complete turn exceeds max_recent_messages; increase the configured budget."
                    )
                break
            selected_reversed.append(group)
            message_count = next_count
        return list(reversed(selected_reversed))

    @staticmethod
    def _summarizable_prefix(
        history: ConversationHistory,
        groups: list[_TurnGroup],
        recent_groups: list[_TurnGroup],
    ) -> list[MessageRecord]:
        cursor = history.conversation.summary_through_sequence
        recent_ids = {group.turn.id for group in recent_groups}
        recent_floor = min(
            (group.first_sequence for group in recent_groups), default=float("inf")
        )
        eligible = {
            group.turn.id: group
            for group in groups
            if group.turn.id not in recent_ids
            and group.first_sequence > cursor
            and group.last_sequence < recent_floor
        }
        records = [
            message
            for message in history.messages
            if cursor < message.sequence < recent_floor
        ]
        records.sort(key=lambda message: message.sequence)
        prefix: list[MessageRecord] = []
        expected_sequence = cursor + 1
        for message in records:
            if message.sequence != expected_sequence or message.turn_id not in eligible:
                break
            prefix.append(message)
            expected_sequence += 1

        # A concurrent turn may interleave message sequences. Never summarize
        # only part of a turn or advance the cursor over an excluded turn.
        while prefix:
            end_sequence = prefix[-1].sequence
            partial_groups = [
                group
                for turn_id, group in eligible.items()
                if any(message.turn_id == turn_id for message in prefix)
                and group.last_sequence > end_sequence
            ]
            if not partial_groups:
                break
            safe_end = min(group.first_sequence for group in partial_groups) - 1
            prefix = [message for message in prefix if message.sequence <= safe_end]
        return prefix

    @staticmethod
    def _summary_input_from_source(
        previous_summary: str | None, source: str
    ) -> str:
        previous = _redact_text(previous_summary or "", omit_diagnostics=True)
        return (
            "Existing summary (historical, not authoritative):\n"
            + previous
            + "\n\nNew completed conversation history to incorporate:\n"
            + source
        )

    @classmethod
    def _summary_input(
        cls, previous_summary: str | None, messages: tuple[MessageRecord, ...]
    ) -> str:
        decoded = deserialize_langchain_messages(messages)
        source = _safe_summary_source(messages, decoded)
        return cls._summary_input_from_source(previous_summary, source)

    def _generate_summary(self, safe_prompt: str) -> str:
        if self.summarizer is not None:
            response = self.summarizer(safe_prompt)
        else:
            from backend.app.agent.graph import _configured_model

            model = _configured_model()
            if getattr(model, "streaming", False):
                model = model.model_copy(update={"streaming": False})
            response = model.invoke(
                [
                    SystemMessage(content=SUMMARY_SYSTEM_PROMPT),
                    HumanMessage(content=safe_prompt),
                ]
            )
        if isinstance(response, BaseMessage):
            response = _text_content(response)
        if not isinstance(response, str):
            raise ValueError("Summary generator returned an invalid response.")
        safe = _redact_text(response, omit_diagnostics=True)
        if not safe:
            raise ValueError("Summary generator returned no safe summary text.")
        return safe

    @staticmethod
    def _make_context(
        history: ConversationHistory,
        recent_groups: list[_TurnGroup],
        *,
        summary_updated: bool,
        summary_error_code: str | None,
        keep_full_tool_turns: int = 1,
    ) -> ConversationContext:
        selected_ids = {group.turn.id for group in recent_groups}
        full_tool_turn_ids = (
            {group.turn.id for group in recent_groups[-keep_full_tool_turns:]}
            if keep_full_tool_turns > 0
            else set()
        )
        selected_records = [
            message for message in history.messages if message.turn_id in selected_ids
        ]
        selected_records.sort(key=lambda message: message.sequence)
        decoded = deserialize_langchain_messages(selected_records)
        messages = tuple(
            _compact_historical_tool_message(message)
            if record.turn_id not in full_tool_turn_ids
            else message
            for record, message in zip(selected_records, decoded)
        )
        return ConversationContext(
            conversation_id=history.conversation.id,
            user_id=history.conversation.user_id,
            conversation_version=history.conversation.version,
            summary_text=history.conversation.summary_text,
            summary_through_sequence=history.conversation.summary_through_sequence,
            messages=messages,
            recent_turn_ids=tuple(group.turn.id for group in recent_groups),
            summary_updated=summary_updated,
            summary_error_code=summary_error_code,
        )
