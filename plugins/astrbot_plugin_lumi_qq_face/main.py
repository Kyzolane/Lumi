from __future__ import annotations

import re
import sys
from typing import Any

from astrbot.api import AstrBotConfig, logger, star
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.core.message.components import At, Face, Plain, Reply

from .face_resolver import (
    extract_mface_tokens,
    extract_raw_face_texts,
    load_face_maps,
    parse_extra_face_map,
    resolve_face_token,
    strip_consumed_wake_prefix,
)

_LEGACY_FACE_PLACEHOLDER_RE = re.compile(r"\[(?:表情|Sticker):\s*(\d+)\]")


class LumiQQFacePlugin(star.Star):
    """Translate QQ official Face and mface segments into readable Chinese text."""

    def __init__(self, context: star.Context, config: AstrBotConfig | None = None):
        super().__init__(context)
        self.config = config or {}
        self.sysface_map, self.emoji_map = load_face_maps()
        self.extra_face_map = parse_extra_face_map(self.config.get("extra_face_map"))
        logger.info(
            f"[lumi_qq_face] 已加载 QQ 表情映射表: sysface={len(self.sysface_map)}, "
            f"emoji={len(self.emoji_map)}, custom={len(self.extra_face_map)}"
        )

    def _resolve_face(self, face_id: Any, raw_hints: dict[str, str] | None = None) -> str:
        fid = str(face_id).strip() if face_id is not None else ""
        hint = raw_hints.get(fid) if raw_hints else None
        return resolve_face_token(
            face_id=fid,
            sysface_map=self.sysface_map,
            emoji_map=self.emoji_map,
            extra_map=self.extra_face_map,
            raw_text=hint,
        )

    def _rebuild_message_str(
        self,
        chain: list[Any],
        self_id: str,
        consumed_wake_prefix: str | None = None,
    ) -> str:
        parts: list[str] = []
        first_at_self_skipped = False
        for comp in chain:
            if isinstance(comp, Plain):
                parts.append(comp.text)
            elif isinstance(comp, At):
                qq = str(getattr(comp, "qq", ""))
                if qq == "all":
                    continue
                if qq == self_id and not first_at_self_skipped:
                    first_at_self_skipped = True
                    continue
                name = getattr(comp, "name", "") or ""
                parts.append(f" @{name}({qq}) ")
        rebuilt = "".join(parts)
        return strip_consumed_wake_prefix(rebuilt, consumed_wake_prefix)

    def _rewrite_chain_faces(
        self,
        chain: list[Any],
        raw_hints: dict[str, str] | None = None,
    ) -> tuple[list[Any], bool]:
        changed = False
        new_chain: list[Any] = []
        for comp in chain:
            if isinstance(comp, Face):
                token = self._resolve_face(getattr(comp, "id", ""), raw_hints=raw_hints)
                new_chain.append(Plain(text=token))
                changed = True
            else:
                new_chain.append(comp)
        return new_chain, changed

    @filter.event_message_type(filter.EventMessageType.ALL, priority=sys.maxsize)
    async def normalize_qq_faces(self, event: AstrMessageEvent):
        """Convert QQ Face / mface into readable Plain text before all downstream stages."""
        if not self.config.get("enabled", True):
            return
        if event.get_extra("_lumi_qq_face_resolved"):
            return
        if event.get_sender_id() == event.get_self_id():
            return
        if event.get_extra("handlers_parsed_params", {}):
            return

        msg_obj = getattr(event, "message_obj", None)
        chain = getattr(msg_obj, "message", None)
        if not isinstance(chain, list):
            return

        raw_msg = getattr(msg_obj, "raw_message", None)
        raw_hints = extract_raw_face_texts(raw_msg)

        # 1. Translate top-level Face components
        new_chain, top_changed = self._rewrite_chain_faces(chain, raw_hints=raw_hints)

        # 2. Translate Face components inside quoted Reply messages
        reply_changed = False
        if self.config.get("enable_reply_face", True):
            self_id = str(event.get_self_id() or "")
            for comp in new_chain:
                if isinstance(comp, Reply) and isinstance(getattr(comp, "chain", None), list):
                    rewritten_reply_chain, changed = self._rewrite_chain_faces(comp.chain)
                    if changed:
                        comp.chain = rewritten_reply_chain
                        rebuilt_reply = self._rebuild_message_str(
                            rewritten_reply_chain, self_id=self_id
                        )
                        comp.message_str = rebuilt_reply
                        comp.text = rebuilt_reply
                        reply_changed = True

        # 3. Restore QQ market faces (mface) ignored by aiocqhttp adapter
        mface_added = False
        if self.config.get("enable_mface_summary", True):
            mface_tokens = extract_mface_tokens(raw_msg)
            if mface_tokens:
                for token in mface_tokens:
                    new_chain.append(Plain(text=token))
                mface_added = True

        if not (top_changed or reply_changed or mface_added):
            return

        msg_obj.message = new_chain
        if top_changed or mface_added:
            consumed_prefix = event.get_extra("_consumed_wake_prefix")
            rebuilt = self._rebuild_message_str(
                new_chain,
                self_id=str(event.get_self_id() or ""),
                consumed_wake_prefix=consumed_prefix if isinstance(consumed_prefix, str) else None,
            )
            event.message_str = rebuilt
            if hasattr(msg_obj, "message_str"):
                msg_obj.message_str = rebuilt

        event.set_extra("_lumi_qq_face_resolved", True)
        logger.info(
            f"[lumi_qq_face] 已转换 QQ 表情 | {event.unified_msg_origin} | "
            f"top={top_changed} reply={reply_changed} mface={mface_added} | "
            f"{(event.message_str or '')[:80]}"
        )

    def _replace_legacy_placeholders(self, text: str) -> str:
        if not text or ("表情:" not in text and "Sticker:" not in text):
            return text
        return _LEGACY_FACE_PLACEHOLDER_RE.sub(
            lambda m: self._resolve_face(m.group(1)),
            text,
        )

    @filter.on_llm_request()
    async def rewrite_legacy_placeholders(self, event: AstrMessageEvent, req: Any):
        """Fallback: translate any legacy [表情:119] / [Sticker: 119] in history/extra parts."""
        if not self.config.get("enabled", True) or req is None:
            return
        if isinstance(getattr(req, "prompt", None), str):
            req.prompt = self._replace_legacy_placeholders(req.prompt)
        for part in getattr(req, "extra_user_content_parts", None) or ():
            if isinstance(getattr(part, "text", None), str):
                part.text = self._replace_legacy_placeholders(part.text)
        for msg in getattr(req, "contexts", None) or ():
            if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                msg["content"] = self._replace_legacy_placeholders(msg["content"])
