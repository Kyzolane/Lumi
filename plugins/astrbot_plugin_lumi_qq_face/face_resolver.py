from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_DEFAULT_MAP_PATH = Path(__file__).with_name("face_map.json")


def load_face_maps(map_path: Path | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """Load official NTQQ sysface and emoji QCid maps."""
    path = map_path or _DEFAULT_MAP_PATH
    data = json.loads(path.read_text(encoding="utf-8"))
    sysface = {str(k): str(v) for k, v in (data.get("sysface") or {}).items()}
    emoji = {str(k): str(v) for k, v in (data.get("emoji") or {}).items()}
    return sysface, emoji


def parse_extra_face_map(entries: list[str] | None) -> dict[str, str]:
    """Parse user-configured ['459=名称', ...] overrides."""
    result: dict[str, str] = {}
    if not entries:
        return result
    for item in entries:
        if not isinstance(item, str) or "=" not in item:
            continue
        left, right = item.split("=", 1)
        face_id = left.strip()
        label = clean_face_label(right)
        if face_id and label:
            result[face_id] = label
    return result


def clean_face_label(raw: str | None) -> str:
    """Normalize QQ faceText/summary like '/勾引' or '[无语]' -> '勾引' / '无语'."""
    if not raw:
        return ""
    text = str(raw).strip()
    text = re.sub(r"^/+", "", text).strip()
    if len(text) >= 2 and text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
    return text


def resolve_face_token(
    face_id: Any,
    sysface_map: dict[str, str],
    emoji_map: dict[str, str],
    extra_map: dict[str, str] | None = None,
    raw_text: str | None = None,
) -> str:
    """Return a human- and LLM-readable token for a QQ Face ID."""
    fid = str(face_id).strip() if face_id is not None else ""
    cleaned_raw = clean_face_label(raw_text)
    if cleaned_raw:
        return f"[QQ表情:{cleaned_raw}]"

    if extra_map and fid in extra_map:
        return f"[QQ表情:{extra_map[fid]}]"

    if fid in sysface_map:
        return f"[QQ表情:{sysface_map[fid]}]"

    if fid in emoji_map:
        return f"[QQ表情:{emoji_map[fid]}]"

    # Handle supplementary-plane Unicode emoji codepoints (e.g. 128522 -> 😊)
    if fid.isdigit():
        codepoint = int(fid)
        if 0x1F000 <= codepoint <= 0x1FAFF:
            try:
                ch = chr(codepoint)
                if ch.isprintable():
                    return f"[QQ表情:{ch}]"
            except ValueError:
                pass

    return f"[QQ表情#{fid}]" if fid else "[QQ表情]"


def extract_raw_segments(raw_message: Any) -> list[dict[str, Any]]:
    """Extract raw OneBot v11 message segment dicts if available."""
    if raw_message is None:
        return []
    segs = None
    if isinstance(raw_message, dict):
        segs = raw_message.get("message")
    else:
        segs = getattr(raw_message, "message", None)
    if not isinstance(segs, list):
        return []
    return [seg for seg in segs if isinstance(seg, dict)]


def extract_raw_face_texts(raw_message: Any) -> dict[str, str]:
    """Collect optional faceText hints from raw OneBot face segments if present."""
    hints: dict[str, str] = {}
    for seg in extract_raw_segments(raw_message):
        if seg.get("type") != "face":
            continue
        data = seg.get("data") or {}
        if not isinstance(data, dict):
            continue
        fid = str(data.get("id", "")).strip()
        if not fid:
            continue
        raw_obj = data.get("raw")
        face_text = ""
        if isinstance(raw_obj, dict):
            face_text = str(raw_obj.get("faceText") or raw_obj.get("text") or "")
        if not face_text:
            face_text = str(data.get("text") or "")
        cleaned = clean_face_label(face_text)
        if cleaned:
            hints[fid] = cleaned
    return hints


def extract_mface_tokens(raw_message: Any) -> list[str]:
    """Extract readable summaries for QQ market faces (mface) skipped by aiocqhttp."""
    tokens: list[str] = []
    for seg in extract_raw_segments(raw_message):
        if seg.get("type") != "mface":
            continue
        data = seg.get("data") or {}
        if not isinstance(data, dict):
            continue
        summary = clean_face_label(data.get("summary") or data.get("text"))
        if summary:
            tokens.append(f"[QQ商城表情:{summary}]")
        else:
            tokens.append("[QQ商城表情]")
    return tokens


def strip_consumed_wake_prefix(text: str, consumed_prefix: str | None) -> str:
    """Re-apply WakingCheckStage wake_prefix removal to a rebuilt message_str."""
    stripped = text.strip()
    if consumed_prefix and stripped.startswith(consumed_prefix):
        return stripped[len(consumed_prefix) :].strip()
    return stripped
