import asyncio
import re
import base64

import aiohttp
from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Plain, Record
from astrbot.api.star import Context, Star


class LumiBreeze(Star):
    def __init__(self, context: Context, config):
        super().__init__(context)
        self.config = config
        self.generation_lock = asyncio.Lock()

    @filter.command("语音")
    async def voice(self, event: AstrMessageEvent):
        if event.get_platform_name() != "aiocqhttp":
            return
        is_owner = str(event.get_sender_id()) == "869800068"
        group_id = str(event.get_group_id() or "")
        allowed_groups = set(re.split(r"[,，\s]+", self.config.get("allowed_groups", "")))
        permissions = {}
        for entry in self.config.get("group_permissions", []):
            match = re.fullmatch(r"\s*(\d+)\s*[:：]\s*(仅管理员|全体成员)\s*", entry)
            if match:
                permissions[match[1]] = match[2]
        allowed = is_owner
        if group_id:
            allowed = permissions.get(group_id) == "全体成员" or (
                is_owner and (group_id in permissions or group_id in allowed_groups)
            )
        if not allowed:
            event.stop_event()
            return

        parts = event.message_str.split(maxsplit=1)
        prompt = parts[1].strip() if len(parts) == 2 else ""
        if not prompt:
            yield event.plain_result("用法：/语音 你想问 Lumi 的话")
            return

        event.message_str = prompt
        event.is_at_or_wake_command = True
        event.set_extra("lumi_breeze_reply", True)

    @filter.on_decorating_result()
    async def speak_reply(self, event: AstrMessageEvent):
        if not event.get_extra("lumi_breeze_reply"):
            return
        result = event.get_result()
        if result is None or not result.is_llm_result():
            return

        speech = "".join(part.text for part in result.chain if isinstance(part, Plain)).strip()
        if not speech:
            return

        key = self.config.get("api_key", "").strip()
        voice_id = self.config.get("voice_id", "").strip()
        if not key or not re.fullmatch(r"voc_[A-Za-z0-9_-]+", voice_id):
            return
        if self.generation_lock.locked():
            return

        async with self.generation_lock:
            try:
                async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=60)
                ) as session:
                    async with session.post(
                        f"https://api.breeze.blue/v1/text-to-speech/{voice_id}",
                        headers={"xi-api-key": key},
                        json={"text": speech[:300], "model_id": "breeze-tts-2"},
                        allow_redirects=False,
                    ) as response:
                        if response.status != 200:
                            logger.warning(f"Lumi voice synthesis returned HTTP {response.status}")
                            return
                        audio = bytearray()
                        async for chunk in response.content.iter_chunked(65536):
                            audio.extend(chunk)
                            if len(audio) > 8 * 1024 * 1024:
                                raise ValueError("audio exceeds size limit")
                if not audio:
                    raise ValueError("empty audio")
                record = Record.fromBase64(base64.b64encode(audio).decode("ascii"), text=speech[:300])
                event.set_extra("lumi_breeze_reply", False)
                if len(speech) <= 300:
                    result.chain = [record, *(part for part in result.chain if not isinstance(part, Plain))]
                else:
                    result.chain = [record, *result.chain]
            except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as exc:
                logger.warning(f"Lumi voice synthesis failed: {type(exc).__name__}")