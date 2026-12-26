from __future__ import annotations

import hashlib
import json
import re
from enum import Enum
from typing import Any

from backend.app.agent.mcp_client import PreviewReceipt


class ConfirmationIntent(str, Enum):
    YES = "yes"
    NO = "no"
    AMBIGUOUS = "ambiguous"
    OTHER = "other"


_YES_PHRASES = {
    "yes",
    "yes please",
    "yes place it",
    "yes place the order",
    "yes proceed",
    "confirm",
    "confirm order",
    "i confirm",
    "place the order",
    "proceed with order",
}
_NO_PHRASES = {
    "no",
    "no thanks",
    "no thank you",
    "cancel",
    "cancel order",
    "cancel the preview",
    "do not place it",
    "don't place it",
}
_AMBIGUOUS_PHRASES = {
    "maybe",
    "maybe yes",
    "probably",
    "okay",
    "ok",
    "sure",
    "sounds good",
    "i think so",
    "i guess so",
    "yeah",
    "yep",
    "go ahead",
}


def _normalize(message: str) -> str:
    message = message.casefold().replace("\u2019", "'").strip()
    message = re.sub(r"[.!?,;:]+", " ", message)
    return " ".join(message.split())


_NON_CONFIRMATION_ACTION_RE = re.compile(
    r"\b(?:remove|delete|clear|empty|reduce|decrease|lower|increase|update|change|set|"
    r"swap|replace|add|make it|quantity|qty|history|usual|track|view cart|show cart)\b"
)


def classify_confirmation(message: str) -> ConfirmationIntent:
    normalized = _normalize(message)
    if normalized in _YES_PHRASES:
        return ConfirmationIntent.YES
    if normalized in _NO_PHRASES:
        return ConfirmationIntent.NO
    # Allow explicit cart/discovery requests prefixed with no/ok/sure (e.g. "No, reduce
    # quantity to 2") to route to the agent instead of returning a preview message.
    # Leading yes/yeah/yep intentionally stay AMBIGUOUS so placement cannot be tricked.
    if re.match(r"^(?:no|nope|ok|okay|sure)\b", normalized) and _NON_CONFIRMATION_ACTION_RE.search(
        normalized
    ):
        return ConfirmationIntent.OTHER
    if normalized in _AMBIGUOUS_PHRASES or re.match(
        r"^(yes|yeah|yep|no|nope)\b", normalized
    ):
        return ConfirmationIntent.AMBIGUOUS
    return ConfirmationIntent.OTHER


def preview_fingerprint(preview: dict[str, Any]) -> str:
    encoded = json.dumps(preview, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def pending_from_receipt(receipt: PreviewReceipt):
    from backend.app.agent.state import PendingConfirmation

    return PendingConfirmation(
        confirmation_id=receipt.confirmation_id,
        expires_at=receipt.expires_at,
        preview=receipt.summary,
        preview_fingerprint=preview_fingerprint(receipt.summary),
    )


def format_preview_for_confirmation(receipt: PreviewReceipt) -> str:
    preview = receipt.summary
    restaurant = preview.get("restaurant") or {}
    restaurant_name = restaurant.get("name", "the selected restaurant")
    lines = [f"Order preview for {restaurant_name}:"]
    for item in preview.get("items", []):
        name = item.get("name", "Item")
        quantity = item.get("quantity", 0)
        unit_price = item.get("unit_price", "?")
        line_total = item.get("line_total", "?")
        lines.append(f"- {name} x {quantity} \u2014 INR {line_total} (INR {unit_price} each)")
    lines.append(f"Total: INR {preview.get('subtotal', '?')}")
    expiry = receipt.expires_at.isoformat().replace("+00:00", " UTC")
    lines.append(f"This preview expires at {expiry}.")
    if preview.get("requires_extra_confirmation"):
        lines.append(
            "This order exceeds INR 2,000 and requires an additional explicit confirmation before it can be placed."
        )
    lines.append("Reply YES to place this exact order, or NO to discard this preview.")
    return "\n".join(lines)


def format_high_value_reconfirmation(subtotal: Any, expires_at: Any) -> str:
    expiry = expires_at.isoformat().replace("+00:00", " UTC")
    return "\n".join(
        [
            f"High-value order check: your order total is INR {subtotal}, which exceeds INR 2,000.",
            "No order has been placed yet.",
            f"This preview expires at {expiry}.",
            "Please confirm a second time. Reply YES to place this exact order, or NO to discard this preview.",
        ]
    )
