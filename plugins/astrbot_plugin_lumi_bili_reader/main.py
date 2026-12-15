from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import urllib.parse
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_WBI_MIXIN_INDEX = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]

_BVID_RE = re.compile(r"\b(BV[0-9A-Za-z]{10})\b")
_AVID_RE = re.compile(r"(?:bilibili\.com/video/|\b)av(\d{4,12})\b", re.IGNORECASE)
_SHORT_URL_RE = re.compile(r"https?://(?:b23\.tv|bili2233\.cn)/[0-9A-Za-z_-]+", re.IGNORECASE)
_REFER_RE = re.compile(
    r"(看下?这个|看看这个|帮我看|这个视频|刚发的|上面那个|上个视频|这条视频|b站|B站|视频讲|讲了啥|讲什么|什么内容|总结一下)",
    re.IGNORECASE,
)
_ASR_TAG_RE = re.compile(r"<\|[^|>]*\|>")
_MEANINGFUL_CHAR_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")

_TEMP_ROOT = Path("/AstrBot/data/temp/lumi_bili_reader")
_MAX_AUDIO_BYTES = 14 * 1024 * 1024
_MAX_CACHE_ITEMS = 48
_VIDEO_CACHE_TTL = 3600.0
_TEMP_RETENTION_SECONDS = 7200.0
_MAX_TOTAL_IMAGES_FOR_AGY = 7


@dataclass
class VideoAnalysis:
    bvid: str
    aid: int
    title: str
    owner: str
    tname: str
    duration: int
    desc: str
    view_count: int = 0
    like_count: int = 0
    subtitle_text: str = ""
    ai_summary: str = ""
    asr_text: str = ""
    asr_is_music_only: bool = False
    hot_comments: list[str] = field(default_factory=list)
    frame_paths: list[str] = field(default_factory=list)
    source_notes: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    elapsed_s: float = 0.0

    def has_valid_frames(self) -> bool:
        return bool(self.frame_paths) and all(os.path.isfile(p) for p in self.frame_paths)

    def format_for_llm(self) -> str:
        mins, secs = divmod(max(0, self.duration), 60)
        lines = [
            "【B站视频自动解析内容（供你以自己的人格自然回复，不要生硬复读模板）】",
            f"- 标题：{self.title}",
            f"- BV号：{self.bvid} | UP主：{self.owner} | 分区：{self.tname} | 时长：{mins}分{secs:02d}秒 | 播放：{self.view_count} | 点赞：{self.like_count}",
        ]
        if self.desc:
            lines.append(f"- 简介：{self.desc[:300]}")
        if self.ai_summary:
            lines.append(f"- B站AI总结：{self.ai_summary[:1200]}")
        if self.subtitle_text:
            lines.append(f"- 视频字幕：{self.subtitle_text[:2800]}")
        elif self.asr_text:
            lines.append(f"- 音频听写逐字稿：{self.asr_text[:2800]}")
        elif self.asr_is_music_only:
            lines.append("- 音频情况：基本为纯背景音乐/无明显人声口播，请重点结合附带的视频关键帧画面与热评理解内容。")
        if self.hot_comments:
            lines.append("- 热门评论参考：")
            for idx, c in enumerate(self.hot_comments[:5], 1):
                lines.append(f"  {idx}. {c}")
        if self.frame_paths:
            lines.append(
                f"- 画面关键帧：已附带 {len(self.frame_paths)} 张按时间顺序抽取的视频画面截图，请结合画面中的文字、图表、梗与场景一起理解。"
            )
        if self.source_notes:
            lines.append(f"- 解析备注：{'；'.join(self.source_notes)}")
        return "\n".join(lines)


def clean_asr_text(raw: str) -> tuple[str, bool]:
    """Strip SenseVoice special tags/music markers and detect pure-BGM output."""
    if not raw:
        return "", False
    cleaned = _ASR_TAG_RE.sub("", raw)
    no_music = re.sub(r"[🎼🎵🎶♪♫\s]+", " ", cleaned).strip()
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", no_music)
    en_words = re.findall(r"[A-Za-z]{3,}", no_music)
    # Pure BGM typically produces kana/music notes and at most 1-3 filler words like "Yeah"/"The"
    if len(cjk_chars) < 15 and len(en_words) < 8:
        return "", True
    return no_music, False


def rank_cdn_urls(urls: list[str], *, prefer_cosov: bool = False) -> list[str]:
    """Rank Bilibili DASH CDN URLs for overseas (Japan) VPS stability."""
    deduped: list[str] = []
    seen: set[str] = set()
    for u in urls:
        if u and u not in seen:
            seen.add(u)
            deduped.append(u)

    def score(u: str) -> int:
        host = (urllib.parse.urlparse(u).hostname or "").lower()
        if prefer_cosov:
            if "cosov" in host or "ov." in host:
                return 0
            if "akamaized" in host:
                return 1
            if "mcdn" in host or "pcdn" in host:
                return 3
            return 2
        if "akamaized" in host:
            return 0
        if "cosov" in host or "ov." in host:
            return 1
        if "mcdn" in host or "pcdn" in host:
            return 3
        return 2

    return sorted(deduped, key=score)


def extract_bili_refs_from_text(text: str) -> tuple[str | None, int | None, str | None]:
    """Return (bvid, aid, short_url) from arbitrary text or JSON card string."""
    if not text:
        return None, None, None
    unescaped = text.replace("\\/", "/")
    m_bv = _BVID_RE.search(unescaped)
    if m_bv:
        return m_bv.group(1), None, None
    m_av = _AVID_RE.search(unescaped)
    if m_av:
        return None, int(m_av.group(1)), None
    m_short = _SHORT_URL_RE.search(unescaped)
    if m_short:
        return None, None, m_short.group(0)
    return None, None, None


def extract_all_text_from_event(event: AstrMessageEvent) -> str:
    """Collect plain text, JSON cards, and raw message payloads for link discovery."""
    chunks: list[str] = []
    try:
        plain = event.get_message_str()
        if plain:
            chunks.append(plain)
    except Exception:
        pass
    msg_obj = getattr(event, "message_obj", None)
    if msg_obj is not None:
        raw = getattr(msg_obj, "raw_message", None)
        if raw is not None:
            try:
                chunks.append(json.dumps(raw, ensure_ascii=False) if isinstance(raw, (dict, list)) else str(raw))
            except Exception:
                pass
        chain = getattr(msg_obj, "message", None)
        if isinstance(chain, list):
            for seg in chain:
                for attr in ("text", "data", "url", "title", "content", "message_str"):
                    val = getattr(seg, attr, None)
                    if val:
                        chunks.append(str(val))
                sub_chain = getattr(seg, "chain", None)
                if isinstance(sub_chain, list):
                    for sub in sub_chain:
                        for attr in ("text", "data", "url", "title", "content"):
                            val = getattr(sub, attr, None)
                            if val:
                                chunks.append(str(val))
    return "\n".join(chunks)


def compute_timestamps(duration: int, count: int) -> list[int]:
    """Pick evenly spread representative timestamps avoiding black intro/outro frames."""
    count = max(1, min(6, int(count)))
    if duration <= 3:
        return [0]
    if duration <= 12:
        step = max(1, duration // (count + 1))
        return sorted({min(duration - 1, max(1, step * (i + 1))) for i in range(count)})
    start = max(1, int(duration * 0.08))
    end = max(start + 1, min(duration - 4, int(duration * 0.88)))
    if count == 1:
        return [(start + end) // 2]
    span = end - start
    return sorted({int(start + span * i / (count - 1)) for i in range(count)})


class LumiBiliReader(Star):
    def __init__(self, context: Context, config: dict[str, Any] | None = None):
        super().__init__(context)
        self.config = config or {}
        self._sem = asyncio.Semaphore(2)
        self._video_cache: OrderedDict[str, VideoAnalysis] = OrderedDict()
        self._recent_chat_links: dict[str, tuple[str, float]] = {}
        self._wbi_key: tuple[str, float] | None = None
        self._inflight: dict[str, asyncio.Task[VideoAnalysis]] = {}

    # ── Config helpers (auto-reuse existing Bilibili & SiliconFlow credentials) ──

    @property
    def enabled(self) -> bool:
        return bool(self.config.get("enabled", True))

    def _get_bili_cookie(self) -> str:
        own = str(self.config.get("bili_cookie", "") or "").strip()
        if own:
            return own
        legacy_path = Path("/AstrBot/data/config/astrbot_plugin_bilibili_ai_bot_config.json")
        if legacy_path.is_file():
            try:
                data = json.loads(legacy_path.read_text(encoding="utf-8-sig"))
                parts = []
                for key, ck in (
                    ("SESSDATA", "SESSDATA"),
                    ("BILI_JCT", "bili_jct"),
                    ("BUVID3", "buvid3"),
                    ("BUVID4", "buvid4"),
                    ("DEDE_USER_ID", "DedeUserID"),
                ):
                    val = str(data.get(key, "") or "").strip()
                    if val:
                        parts.append(f"{ck}={val}")
                if parts:
                    return "; ".join(parts)
            except Exception:
                pass
        return ""

    def _get_asr_api_key(self) -> str:
        own = str(self.config.get("asr_api_key", "") or "").strip()
        if own:
            return own
        img_cfg_path = Path("/AstrBot/data/config/astrbot_plugin_gemini_image_generation_config.json")
        if img_cfg_path.is_file():
            try:
                data = json.loads(img_cfg_path.read_text(encoding="utf-8-sig"))
                for ov in data.get("provider_settings", {}).get("provider_overrides", []):
                    if "siliconflow" in str(ov.get("api_base", "")).lower():
                        ks = ov.get("api_keys")
                        if isinstance(ks, list) and ks and str(ks[0]).strip():
                            return str(ks[0]).strip()
                        if isinstance(ks, str) and ks.strip():
                            return ks.strip()
            except Exception:
                pass
        return ""

    def _chat_key(self, event: AstrMessageEvent) -> str:
        try:
            gid = event.get_group_id()
            if gid:
                return f"group:{gid}"
            uid = event.get_sender_id()
            if uid:
                return f"private:{uid}"
        except Exception:
            pass
        return str(getattr(event, "unified_msg_origin", "global"))

    def _cleanup_temp_dir(self) -> None:
        if not _TEMP_ROOT.is_dir():
            return
        now = time.time()
        try:
            for item in _TEMP_ROOT.iterdir():
                try:
                    age = now - item.stat().st_mtime
                    if age > _TEMP_RETENTION_SECONDS:
                        if item.is_dir():
                            shutil.rmtree(item, ignore_errors=True)
                        else:
                            item.unlink(missing_ok=True)
                except Exception:
                    continue
        except Exception:
            pass

    # ── Bilibili API & WBI helpers ──

    def _bili_headers(self, referer: str = "https://www.bilibili.com/") -> dict[str, str]:
        hdrs = {
            "User-Agent": _UA,
            "Referer": referer,
            "Origin": "https://www.bilibili.com",
            "Accept": "application/json, text/plain, */*",
        }
        cookie = self._get_bili_cookie()
        if cookie:
            hdrs["Cookie"] = cookie
        return hdrs

    async def _get_wbi_mixin_key(self, client: httpx.AsyncClient) -> str:
        now = time.time()
        if self._wbi_key and now - self._wbi_key[1] < 3600:
            return self._wbi_key[0]
        r = await client.get("https://api.bilibili.com/x/web-interface/nav", headers=self._bili_headers())
        r.raise_for_status()
        wbi = r.json().get("data", {}).get("wbi_img", {})
        img_k = str(wbi.get("img_url", "")).rsplit("/", 1)[-1].split(".")[0]
        sub_k = str(wbi.get("sub_url", "")).rsplit("/", 1)[-1].split(".")[0]
        raw = img_k + sub_k
        if len(raw) < 64:
            return ""
        mixin = "".join(raw[i] for i in _WBI_MIXIN_INDEX)[:32]
        self._wbi_key = (mixin, now)
        return mixin

    async def _wbi_get(self, client: httpx.AsyncClient, url: str, params: dict[str, Any], referer: str) -> dict[str, Any]:
        mixin = await self._get_wbi_mixin_key(client)
        p = dict(params)
        p["wts"] = int(time.time())
        items = sorted((k, "".join(c for c in str(v) if c not in "!'()*")) for k, v in p.items())
        if mixin:
            q = urllib.parse.urlencode(items)
            p["w_rid"] = hashlib.md5((q + mixin).encode()).hexdigest()
        r = await client.get(url, params=p, headers=self._bili_headers(referer))
        r.raise_for_status()
        return r.json()

    async def _resolve_ref_to_bvid(
        self, client: httpx.AsyncClient, bvid: str | None, aid: int | None, short_url: str | None
    ) -> str | None:
        if bvid:
            return bvid
        if short_url:
            try:
                r = await client.get(
                    short_url,
                    headers={"User-Agent": _UA},
                    follow_redirects=True,
                    timeout=10.0,
                )
                b2, a2, _ = extract_bili_refs_from_text(str(r.url))
                if b2:
                    return b2
                if a2:
                    aid = a2
            except Exception as exc:
                logger.warning(f"[LumiBiliReader] 短链展开失败 {short_url}: {exc}")
        if aid:
            try:
                r = await client.get(
                    "https://api.bilibili.com/x/web-interface/view",
                    params={"aid": aid},
                    headers=self._bili_headers(),
                )
                data = r.json().get("data", {})
                if data.get("bvid"):
                    return str(data["bvid"])
            except Exception as exc:
                logger.warning(f"[LumiBiliReader] av{aid} 转 BV 失败: {exc}")
        return None

    # ── Core Dual-Channel Video Reader ──

    async def analyze_video(self, bvid: str) -> VideoAnalysis:
        cached = self._video_cache.get(bvid)
        if cached and (time.time() - cached.created_at) < _VIDEO_CACHE_TTL:
            if not self.config.get("enable_key_frames", True) or cached.has_valid_frames():
                self._video_cache.move_to_end(bvid)
                return cached

        existing_task = self._inflight.get(bvid)
        if existing_task is not None and not existing_task.done():
            return await existing_task

        task = asyncio.create_task(self._analyze_video_uncached(bvid))
        self._inflight[bvid] = task
        try:
            result = await task
            self._video_cache[bvid] = result
            self._video_cache.move_to_end(bvid)
            while len(self._video_cache) > _MAX_CACHE_ITEMS:
                self._video_cache.popitem(last=False)
            return result
        finally:
            if self._inflight.get(bvid) is task:
                self._inflight.pop(bvid, None)

    async def _analyze_video_uncached(self, bvid: str) -> VideoAnalysis:
        t0 = time.monotonic()
        referer = f"https://www.bilibili.com/video/{bvid}/"
        async with self._sem:
            self._cleanup_temp_dir()
            async with httpx.AsyncClient(timeout=15.0) as client:
                # 1. Basic video metadata
                vr = await client.get(
                    "https://api.bilibili.com/x/web-interface/view",
                    params={"bvid": bvid},
                    headers=self._bili_headers(referer),
                )
                vr.raise_for_status()
                vjson = vr.json()
                if vjson.get("code") != 0 or not vjson.get("data"):
                    raise RuntimeError(f"B站视频信息获取失败 code={vjson.get('code')} msg={vjson.get('message')}")
                vd = vjson["data"]
                aid = int(vd.get("aid") or 0)
                cid = int(vd.get("cid") or 0)
                up_mid = int((vd.get("owner") or {}).get("mid") or 0)
                duration = int(vd.get("duration") or 0)
                stat = vd.get("stat") or {}
                analysis = VideoAnalysis(
                    bvid=bvid,
                    aid=aid,
                    title=str(vd.get("title") or ""),
                    owner=str((vd.get("owner") or {}).get("name") or ""),
                    tname=str(vd.get("tname") or ""),
                    duration=duration,
                    desc=str(vd.get("desc") or "").strip(),
                    view_count=int(stat.get("view") or 0),
                    like_count=int(stat.get("like") or 0),
                )

                # 2. Fetch subtitles, AI conclusion, hot comments, and DASH playurl in parallel
                sub_task = self._fetch_subtitles(client, bvid, aid, cid, referer)
                conc_task = self._fetch_ai_conclusion(client, bvid, cid, up_mid, referer)
                cmt_task = self._fetch_hot_comments(client, aid, referer)
                play_task = self._fetch_dash_streams(client, bvid, cid, referer)
                sub_text, ai_sum, comments, dash = await asyncio.gather(
                    sub_task, conc_task, cmt_task, play_task, return_exceptions=True
                )

                if isinstance(sub_text, str) and sub_text:
                    analysis.subtitle_text = sub_text
                if isinstance(ai_sum, str) and ai_sum:
                    analysis.ai_summary = ai_sum
                if isinstance(comments, list):
                    analysis.hot_comments = comments
                if not isinstance(dash, dict):
                    dash = {}
                    analysis.source_notes.append("未能拿到视频流（可能为版权地区限制或需大会员）")

                # 3. Audio ASR fallback when no subtitle/AI summary
                need_asr = (
                    bool(self.config.get("enable_audio_asr", True))
                    and len(analysis.subtitle_text) < 80
                    and len(analysis.ai_summary) < 80
                    and bool(dash.get("audio"))
                )
                if need_asr:
                    asr_text, is_music = await self._run_audio_asr(bvid, dash["audio"], referer)
                    analysis.asr_text = asr_text
                    analysis.asr_is_music_only = is_music
                    if is_music:
                        analysis.source_notes.append("无字幕且音频基本为纯BGM")
                elif len(analysis.subtitle_text) >= 80:
                    analysis.source_notes.append("已读取官方/AI字幕")

                # 4. Adaptive keyframe extraction via direct HTTP Range seek (ZERO full MP4 download)
                if bool(self.config.get("enable_key_frames", True)) and dash.get("video"):
                    has_rich_text = (
                        len(analysis.subtitle_text) >= 80
                        or len(analysis.ai_summary) >= 80
                        or len(analysis.asr_text) >= 80
                    )
                    frame_count = int(
                        self.config.get("normal_frame_count", 4)
                        if has_rich_text
                        else self.config.get("silent_frame_count", 6)
                    )
                    frames = await self._extract_keyframes_http(
                        bvid, duration, dash["video"], referer, frame_count
                    )
                    analysis.frame_paths = frames
                    if frames:
                        analysis.source_notes.append(f"已抽取{len(frames)}张关键帧")

                analysis.elapsed_s = round(time.monotonic() - t0, 2)
                logger.info(
                    f"[LumiBiliReader] 完成解析 {bvid}《{analysis.title[:30]}》: "
                    f"sub={len(analysis.subtitle_text)}, ai={len(analysis.ai_summary)}, "
                    f"asr={len(analysis.asr_text)}, music={analysis.asr_is_music_only}, "
                    f"frames={len(analysis.frame_paths)}, time={analysis.elapsed_s}s"
                )
                return analysis

    async def _fetch_subtitles(
        self, client: httpx.AsyncClient, bvid: str, aid: int, cid: int, referer: str
    ) -> str:
        try:
            d = await self._wbi_get(
                client,
                "https://api.bilibili.com/x/player/wbi/v2",
                {"bvid": bvid, "aid": aid, "cid": cid},
                referer,
            )
            subs = (d.get("data") or {}).get("subtitle", {}).get("subtitles") or []
            if not subs:
                return ""
            picked = next((s for s in subs if "zh" in str(s.get("lan", "")).lower()), subs[0])
            sub_url = str(picked.get("subtitle_url") or "")
            if not sub_url:
                return ""
            if sub_url.startswith("//"):
                sub_url = "https:" + sub_url
            sr = await client.get(sub_url, headers={"User-Agent": _UA})
            body = sr.json().get("body") or []
            return " ".join(str(x.get("content", "")).strip() for x in body if x.get("content")).strip()
        except Exception as exc:
            logger.debug(f"[LumiBiliReader] 字幕获取跳过 {bvid}: {exc}")
            return ""

    async def _fetch_ai_conclusion(
        self, client: httpx.AsyncClient, bvid: str, cid: int, up_mid: int, referer: str
    ) -> str:
        try:
            d = await self._wbi_get(
                client,
                "https://api.bilibili.com/x/web-interface/view/conclusion/get",
                {"bvid": bvid, "cid": cid, "up_mid": up_mid},
                referer,
            )
            mr = (d.get("data") or {}).get("model_result") or {}
            parts: list[str] = []
            if mr.get("summary"):
                parts.append(str(mr["summary"]).strip())
            for item in (mr.get("outline") or [])[:6]:
                title = str(item.get("title") or "").strip()
                if title:
                    parts.append(title)
            return "；".join(parts)
        except Exception:
            return ""

    async def _fetch_hot_comments(
        self, client: httpx.AsyncClient, aid: int, referer: str
    ) -> list[str]:
        if not aid:
            return []
        try:
            r = await client.get(
                "https://api.bilibili.com/x/v2/reply/main",
                params={"type": 1, "oid": aid, "mode": 3, "ps": 5},
                headers=self._bili_headers(referer),
            )
            replies = (r.json().get("data") or {}).get("replies") or []
            out: list[str] = []
            for rep in replies[:5]:
                msg = str((rep.get("content") or {}).get("message") or "").replace("\n", " ").strip()
                likes = int(rep.get("like") or 0)
                if msg:
                    out.append(f"[{likes}赞] {msg[:140]}")
            return out
        except Exception:
            return []

    async def _fetch_dash_streams(
        self, client: httpx.AsyncClient, bvid: str, cid: int, referer: str
    ) -> dict[str, Any]:
        try:
            d = await self._wbi_get(
                client,
                "https://api.bilibili.com/x/player/wbi/playurl",
                {"bvid": bvid, "cid": cid, "fnval": 16, "fnver": 0, "fourk": 0},
                referer,
            )
            return (d.get("data") or {}).get("dash") or {}
        except Exception as exc:
            logger.warning(f"[LumiBiliReader] playurl 获取失败 {bvid}: {exc}")
            return {}

    async def _run_audio_asr(
        self, bvid: str, audio_streams: list[dict[str, Any]], referer: str
    ) -> tuple[str, bool]:
        api_key = self._get_asr_api_key()
        if not api_key:
            return "", False
        asr_url = str(self.config.get("asr_api_base") or "https://api.siliconflow.cn/v1/audio/transcriptions")
        asr_model = str(self.config.get("asr_model") or "FunAudioLLM/SenseVoiceSmall")
        max_sec = max(60, int(self.config.get("max_audio_seconds", 720)))

        candidate_urls: list[str] = []
        for s in sorted(audio_streams, key=lambda x: int(x.get("bandwidth") or 0)):
            urls = [s.get("baseUrl")] + list(s.get("backupUrl") or [])
            candidate_urls.extend(rank_cdn_urls([u for u in urls if u], prefer_cosov=False))

        with tempfile.TemporaryDirectory(prefix="bili_asr_") as td:
            m4a_path = os.path.join(td, f"{bvid}.m4a")
            mp3_path = os.path.join(td, f"{bvid}.mp3")
            downloaded = False
            async with httpx.AsyncClient(timeout=30.0) as dl_client:
                for u in candidate_urls[:6]:
                    try:
                        hdrs = {
                            "User-Agent": _UA,
                            "Referer": referer,
                            "Range": f"bytes=0-{_MAX_AUDIO_BYTES - 1}",
                        }
                        async with dl_client.stream("GET", u, headers=hdrs) as resp:
                            if resp.status_code not in (200, 206):
                                continue
                            written = 0
                            with open(m4a_path, "wb") as f:
                                async for chunk in resp.aiter_bytes(65536):
                                    f.write(chunk)
                                    written += len(chunk)
                                    if written >= _MAX_AUDIO_BYTES:
                                        break
                            if written > 1024:
                                downloaded = True
                                break
                    except Exception:
                        continue
            if not downloaded:
                return "", False

            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", m4a_path, "-t", str(max_sec),
                "-ac", "1", "-ar", "16000", "-b:a", "32k",
                mp3_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                await asyncio.wait_for(proc.communicate(), timeout=30.0)
            except asyncio.TimeoutError:
                proc.kill()
                return "", False
            if proc.returncode != 0 or not os.path.isfile(mp3_path):
                return "", False

            try:
                async with httpx.AsyncClient(timeout=60.0) as asr_client:
                    with open(mp3_path, "rb") as f:
                        resp = await asr_client.post(
                            asr_url,
                            headers={"Authorization": f"Bearer {api_key}"},
                            data={"model": asr_model},
                            files={"file": (f"{bvid}.mp3", f, "audio/mpeg")},
                        )
                if resp.status_code == 200:
                    raw_text = str(resp.json().get("text") or "")
                    return clean_asr_text(raw_text)
                logger.warning(f"[LumiBiliReader] ASR 返回 HTTP {resp.status_code}")
            except Exception as exc:
                logger.warning(f"[LumiBiliReader] ASR 调用失败 {bvid}: {exc}")
        return "", False

    async def _extract_keyframes_http(
        self,
        bvid: str,
        duration: int,
        video_streams: list[dict[str, Any]],
        referer: str,
        count: int,
    ) -> list[str]:
        stamps = compute_timestamps(duration, count)
        out_dir = _TEMP_ROOT / f"{bvid}_{int(time.time())}"
        out_dir.mkdir(parents=True, exist_ok=True)
        hdr_str = f"Referer: {referer}\r\nUser-Agent: {_UA}\r\n"

        # Prefer lowest-bandwidth AVC/H264 stream (fastest decode on 2C4G), fallback to any lowest stream
        sorted_streams = sorted(
            video_streams,
            key=lambda x: (0 if "avc" in str(x.get("codecs", "")).lower() else 1, int(x.get("bandwidth") or 0)),
        )
        candidate_urls: list[str] = []
        for s in sorted_streams[:3]:
            urls = [s.get("baseUrl")] + list(s.get("backupUrl") or [])
            candidate_urls.extend(rank_cdn_urls([u for u in urls if u], prefer_cosov=True))

        for vurl in candidate_urls[:6]:
            extracted: list[str] = []
            first_failed = False
            for idx, sec in enumerate(stamps):
                out_jpg = str(out_dir / f"f{idx}_{sec}s.jpg")
                proc = await asyncio.create_subprocess_exec(
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-headers", hdr_str,
                    "-ss", str(sec),
                    "-i", vurl,
                    "-frames:v", "1",
                    "-vf", "scale=768:-2",
                    "-q:v", "5",
                    out_jpg,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                try:
                    _, stderr = await asyncio.wait_for(proc.communicate(), timeout=15.0)
                except asyncio.TimeoutError:
                    proc.kill()
                    if idx == 0:
                        first_failed = True
                        break
                    continue
                if proc.returncode == 0 and os.path.isfile(out_jpg) and os.path.getsize(out_jpg) > 500:
                    extracted.append(out_jpg)
                else:
                    err_msg = stderr.decode("utf-8", "replace").strip()[:120]
                    logger.debug(f"[LumiBiliReader] 抽帧跳过 {bvid} sec={sec}: rc={proc.returncode} {err_msg}")
                    if idx == 0:
                        first_failed = True
                        break
            if not first_failed and extracted:
                return extracted
            for fp in extracted:
                try:
                    os.unlink(fp)
                except OSError:
                    pass
        shutil.rmtree(out_dir, ignore_errors=True)
        return []

    # ── Passive Link Observer (Zero network calls) ──

    @filter.event_message_type(filter.EventMessageType.ALL, priority=90)
    async def on_any_message_cache_bili_link(self, event: AstrMessageEvent) -> None:
        if not self.enabled:
            return
        text = extract_all_text_from_event(event)
        bvid, aid, short_url = extract_bili_refs_from_text(text)
        ref = bvid or (f"av{aid}" if aid else short_url)
        if ref:
            self._recent_chat_links[self._chat_key(event)] = (ref, time.time())

    # ── Automatic Dual-Channel Injection into Lumi's LLM Request ──

    @filter.on_llm_request(priority=50)
    async def on_llm_request_inject_bili(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        if not self.enabled:
            return
        all_text = extract_all_text_from_event(event)
        bvid, aid, short_url = extract_bili_refs_from_text(all_text)

        # If current message doesn't include the link directly, check if user refers to recent link in this chat
        if not (bvid or aid or short_url):
            plain = ""
            try:
                plain = event.get_message_str() or ""
            except Exception:
                pass
            if _REFER_RE.search(plain):
                cached_ref = self._recent_chat_links.get(self._chat_key(event))
                ttl = float(self.config.get("recent_link_ttl_seconds", 1800))
                if cached_ref and (time.time() - cached_ref[1]) <= ttl:
                    bvid, aid, short_url = extract_bili_refs_from_text(cached_ref[0])

        if not (bvid or aid or short_url):
            return

        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resolved_bvid = await self._resolve_ref_to_bvid(client, bvid, aid, short_url)
            if not resolved_bvid:
                return
            self._recent_chat_links[self._chat_key(event)] = (resolved_bvid, time.time())
            analysis = await self.analyze_video(resolved_bvid)
        except Exception as exc:
            logger.warning(f"[LumiBiliReader] 自动解析失败: {exc}")
            return

        # Inject text context + keyframe images cleanly into ProviderRequest
        block = analysis.format_for_llm()
        if isinstance(req.extra_user_content_parts, list):
            req.extra_user_content_parts.append({"type": "text", "text": block})
        else:
            req.prompt = f"{req.prompt or ''}\n\n{block}"

        if analysis.frame_paths:
            if req.image_urls is None:
                req.image_urls = []
            remaining_budget = max(0, _MAX_TOTAL_IMAGES_FOR_AGY - len(req.image_urls))
            for fp in analysis.frame_paths[:remaining_budget]:
                if os.path.isfile(fp) and fp not in req.image_urls:
                    req.image_urls.append(fp)

    # ── Explicit Read-Only LLM Tool & Admin Test Command ──

    @filter.llm_tool(name="read_bilibili_video")
    async def read_bilibili_video(self, event: AstrMessageEvent, url_or_bvid: str) -> str:
        """读取任意 B 站视频的内容（字幕、AI总结、无字幕音频听写、热门评论与画面关键帧信息）。

        Args:
            url_or_bvid(string): B站视频链接、b23.tv短链或BV号（如 BV1sfCUzuEYq）。
        """
        bvid, aid, short_url = extract_bili_refs_from_text(url_or_bvid)
        if not (bvid or aid or short_url):
            return "未从参数中识别到有效的 B 站链接或 BV 号。"
        async with httpx.AsyncClient(timeout=12.0) as client:
            resolved = await self._resolve_ref_to_bvid(client, bvid, aid, short_url)
        if not resolved:
            return "未能解析该 B 站链接对应的 BV 号。"
        try:
            analysis = await self.analyze_video(resolved)
            return analysis.format_for_llm()
        except Exception as exc:
            return f"读取 B 站视频 {resolved} 失败：{exc}"

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("bili_test")
    async def cmd_bili_test(self, event: AstrMessageEvent, target: str = ""):
        """管理员测试命令：/bili_test BV号或链接"""
        bvid, aid, short_url = extract_bili_refs_from_text(target)
        if not (bvid or aid or short_url):
            yield event.plain_result("用法：/bili_test BV号或B站链接")
            return
        async with httpx.AsyncClient(timeout=12.0) as client:
            resolved = await self._resolve_ref_to_bvid(client, bvid, aid, short_url)
        if not resolved:
            yield event.plain_result("未解析出有效 BV 号。")
            return
        try:
            a = await self.analyze_video(resolved)
            summary = (
                f"解析成功：{a.title} ({a.bvid})\n"
                f"UP：{a.owner} | 时长：{a.duration}s | 耗时：{a.elapsed_s}s\n"
                f"字幕：{len(a.subtitle_text)}字 | AI总结：{len(a.ai_summary)}字 | "
                f"听写：{len(a.asr_text)}字(纯BGM={a.asr_is_music_only})\n"
                f"关键帧：{len(a.frame_paths)}张 | 热评：{len(a.hot_comments)}条"
            )
            yield event.plain_result(summary)
        except Exception as exc:
            yield event.plain_result(f"解析失败：{exc}")
