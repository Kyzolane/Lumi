from __future__ import annotations

from typing import Any

from astrbot.api import AstrBotConfig, logger, star
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.core.message.components import At, File, Image, Record, Reply, Video

try:
    from astrbot.core.agent.message import TextPart
except Exception:  # pragma: no cover - fallback for older AstrBot versions
    TextPart = None  # type: ignore[assignment]

from .follow_tracker import MentionFollowTracker, classify_group_message


class LumiMentionFollowPlugin(star.Star):
    """Wake Lumi when a group member sends bare @Lumi followed by their actual message."""

    def __init__(self, context: star.Context, config: AstrBotConfig | None = None):
        super().__init__(context)
        self.config = config or {}
        wait_seconds = self._get_wait_seconds()
        self.tracker = MentionFollowTracker(ttl_seconds=wait_seconds)
        logger.info(
            f"[lumi_mention_follow] 已加载群聊单独@跟进唤醒插件: "
            f"wait_seconds={wait_seconds}s, "
            f"allow_bare_name_prefix={bool(self.config.get('allow_bare_name_prefix', True))}"
        )

    def _get_wait_seconds(self) -> float:
        try:
            return max(5.0, min(300.0, float(self.config.get("wait_seconds", 60))))
        except (TypeError, ValueError):
            return 60.0

    @staticmethod
    def _inspect_components(event: AstrMessageEvent) -> tuple[bool, bool, bool, str | None, bool]:
        """Return (has_at_self, has_at_other, has_reply, reply_sender_id, has_media)."""
        self_id = str(event.get_self_id() or "")
        has_at_self = False
        has_at_other = False
        has_reply = False
        reply_sender_id: str | None = None
        has_media = False

        chain = event.get_messages() or ()
        for comp in chain:
            if isinstance(comp, At):
                qq = str(getattr(comp, "qq", "") or "")
                if qq == self_id and self_id:
                    has_at_self = True
                elif qq and qq != "all":
                    has_at_other = True
            elif isinstance(comp, Reply):
                has_reply = True
                sid = getattr(comp, "sender_id", None)
                if sid is not None and str(sid).strip():
                    reply_sender_id = str(sid).strip()
            elif isinstance(comp, (Image, File, Record, Video)):
                has_media = True

        return has_at_self, has_at_other, has_reply, reply_sender_id, has_media

    # Run after lumi_qq_face (sys.maxsize) & GroupChatContext (maxsize - 2),
    # and BEFORE Heartflow (priority=1000) so follow-ups bypass Heartflow judging.
    @filter.event_message_type(filter.EventMessageType.GROUP_MESSAGE, priority=2000)
    async def on_group_message(self, event: AstrMessageEvent) -> None:
        if not self.config.get("enabled", True):
            return
        sender_id = str(event.get_sender_id() or "").strip()
        self_id = str(event.get_self_id() or "").strip()
        if not sender_id or sender_id == self_id:
            return

        chat_id = str(event.unified_msg_origin or "").strip()
        if not chat_id:
            return

        has_at_self, has_at_other, has_reply, reply_sender_id, has_media = (
            self._inspect_components(event)
        )
        consumed_prefix = event.get_extra("_consumed_wake_prefix")
        is_command = bool(event.get_extra("handlers_parsed_params", {}))

        action = classify_group_message(
            self_id=self_id,
            message_str=event.message_str or "",
            consumed_wake_prefix=consumed_prefix if isinstance(consumed_prefix, str) else None,
            is_at_or_wake_command=bool(event.is_at_or_wake_command),
            has_at_self=has_at_self,
            has_at_other=has_at_other,
            has_reply=has_reply,
            reply_sender_id=reply_sender_id,
            has_media=has_media,
            is_command=is_command,
            allow_bare_name_prefix=bool(self.config.get("allow_bare_name_prefix", True)),
        )

        if action in ("arm_at", "arm_prefix"):
            ttl = self._get_wait_seconds()
            trigger_kind = "at" if action == "arm_at" else "prefix"
            self.tracker.arm(chat_id, sender_id, trigger_kind=trigger_kind, ttl_seconds=ttl)
            logger.info(
                f"[lumi_mention_follow] 记录单独唤醒等待({trigger_kind}) | "
                f"{chat_id} | sender={sender_id} | ttl={int(ttl)}s"
            )
            return

        if action == "clear":
            self.tracker.clear(chat_id, sender_id)
            return

        if action != "followup_candidate":
            return

        matched = self.tracker.consume_if_active(chat_id, sender_id)
        if matched is None:
            return

        elapsed_s, trigger_kind = matched
        event.is_at_or_wake_command = True
        event.is_wake = True
        event.set_extra("_lumi_mention_followup", True)
        event.set_extra("_lumi_mention_followup_delay", round(elapsed_s, 1))
        event.set_extra("_lumi_mention_followup_kind", trigger_kind)
        logger.info(
            f"[lumi_mention_follow] 命中跟进唤醒({trigger_kind}) | "
            f"{chat_id} | sender={sender_id} | delay={elapsed_s:.1f}s | "
            f"msg={(event.message_str or '[媒体消息]')[:60]}"
        )

    @filter.on_llm_request(priority=60)
    async def inject_followup_hint(self, event: AstrMessageEvent, req: Any) -> None:
        if not self.config.get("enabled", True):
            return
        if not self.config.get("inject_llm_hint", True):
            return
        if not event.get_extra("_lumi_mention_followup"):
            return
        if req is None:
            return

        delay = event.get_extra("_lumi_mention_followup_delay")
        kind = event.get_extra("_lumi_mention_followup_kind")
        action_desc = "单独 @ 了你" if kind == "at" else "单独喊了你的名字"
        delay_text = f"约 {max(1, int(round(float(delay))))} 秒前" if isinstance(delay, (int, float)) else "刚才"
        note = (
            f"<system_reminder>该群友在{delay_text}刚刚{action_desc}，"
            "紧接着发了这条消息，是在直接对你说话，请自然回应。</system_reminder>"
        )

        parts = getattr(req, "extra_user_content_parts", None)
        if isinstance(parts, list) and TextPart is not None:
            parts.append(TextPart(text=note))
        elif isinstance(getattr(req, "system_prompt", None), str):
            req.system_prompt = f"{req.system_prompt}\n{note}"
