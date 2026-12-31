from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Literal

ActionType = Literal[
    "arm_at",
    "arm_prefix",
    "followup_candidate",
    "skip_other_target",
    "clear",
    "ignore",
]


@dataclass
class PendingMention:
    created_at: float
    expires_at: float
    trigger_kind: str


class MentionFollowTracker:
    """Per-(chat_id, sender_id) short-lived pending mention tracker."""

    def __init__(self, ttl_seconds: float = 60.0, max_entries: int = 256) -> None:
        self.ttl_seconds = max(5.0, float(ttl_seconds))
        self.max_entries = max(16, int(max_entries))
        self._pending: dict[tuple[str, str], PendingMention] = {}

    def prune(self, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else now
        expired = [k for k, v in self._pending.items() if v.expires_at <= ts]
        for k in expired:
            self._pending.pop(k, None)
        if len(self._pending) > self.max_entries:
            overflow = len(self._pending) - self.max_entries
            oldest_keys = sorted(
                self._pending,
                key=lambda k: self._pending[k].created_at,
            )[:overflow]
            for k in oldest_keys:
                self._pending.pop(k, None)

    def arm(
        self,
        chat_id: str,
        sender_id: str,
        *,
        trigger_kind: str = "at",
        ttl_seconds: float | None = None,
        now: float | None = None,
    ) -> None:
        ts = time.monotonic() if now is None else now
        self.prune(ts)
        ttl = self.ttl_seconds if ttl_seconds is None else max(5.0, float(ttl_seconds))
        self._pending[(chat_id, sender_id)] = PendingMention(
            created_at=ts,
            expires_at=ts + ttl,
            trigger_kind=trigger_kind,
        )
        self.prune(ts)

    def clear(self, chat_id: str, sender_id: str) -> bool:
        return self._pending.pop((chat_id, sender_id), None) is not None

    def consume_if_active(
        self,
        chat_id: str,
        sender_id: str,
        *,
        now: float | None = None,
    ) -> tuple[float, str] | None:
        """Consume and return (elapsed_seconds, trigger_kind) if armed & unexpired."""
        ts = time.monotonic() if now is None else now
        entry = self._pending.pop((chat_id, sender_id), None)
        if entry is None or entry.expires_at <= ts:
            return None
        return max(0.0, ts - entry.created_at), entry.trigger_kind

    def has_active(
        self,
        chat_id: str,
        sender_id: str,
        *,
        now: float | None = None,
    ) -> bool:
        ts = time.monotonic() if now is None else now
        entry = self._pending.get((chat_id, sender_id))
        if entry is None:
            return False
        if entry.expires_at <= ts:
            self._pending.pop((chat_id, sender_id), None)
            return False
        return True


def classify_group_message(
    *,
    self_id: str,
    message_str: str,
    consumed_wake_prefix: str | None,
    is_at_or_wake_command: bool,
    has_at_self: bool,
    has_at_other: bool,
    has_reply: bool,
    reply_sender_id: str | None,
    has_media: bool,
    is_command: bool,
    allow_bare_name_prefix: bool = True,
) -> ActionType:
    """Classify a group message for bare-mention arming or follow-up wakeup."""
    has_text = bool((message_str or "").strip())
    has_substantive_content = has_text or has_media or has_reply

    if is_command:
        return "clear"

    # Case 1: bare @Lumi (only @self, no other @, no text/media/reply)
    if has_at_self and not has_at_other and not has_substantive_content:
        return "arm_at"

    # Case 2: bare name wake prefix (e.g. "lumi" / "Lumi" alone, excluding "/")
    prefix = (consumed_wake_prefix or "").strip()
    if (
        allow_bare_name_prefix
        and is_at_or_wake_command
        and prefix
        and prefix != "/"
        and not has_at_other
        and not has_substantive_content
    ):
        return "arm_prefix"

    # Case 3: already a complete direct wake to Lumi -> clear any stale pending mention
    if is_at_or_wake_command and has_substantive_content:
        return "clear"

    # Case 4: explicitly @ someone else or replying to someone else (without @Lumi)
    if has_at_other and not has_at_self:
        return "skip_other_target"
    if (
        has_reply
        and reply_sender_id
        and str(reply_sender_id) != str(self_id)
        and not has_at_self
    ):
        return "skip_other_target"

    # Case 5: substantive non-wake message from same user -> candidate to consume pending mention
    if has_text or has_media or (has_reply and str(reply_sender_id) == str(self_id)):
        return "followup_candidate"

    return "ignore"
