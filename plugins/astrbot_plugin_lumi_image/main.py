"""Chat bridge to the installed Codex OAuth provider's public image API."""
import asyncio
import base64
from pathlib import Path
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image
from astrbot.api.star import Context, Star, register

@register("astrbot_plugin_lumi_image", "Lumi local", "Lumi OAuth 生图入口", "1.0.1")
class LumiImage(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.tasks = set()
        self.last_status = "尚未生成图片"

    def _provider(self):
        provider = self.context.get_provider_by_id(self.config["provider_id"])
        if provider is None or not callable(getattr(provider, "generate_image", None)):
            return None
        return provider

    def _allowed(self, event):
        return event.unified_msg_origin in self.config["allowed_sessions"]

    async def initialize(self):
        logger.info("[LumiImage] loaded; image API available=%s", self._provider() is not None)

    async def _run(self, event, provider, prompt):
        stage = "生成"
        try:
            images = await asyncio.wait_for(provider.generate_image(prompt=prompt, n=1), timeout=240)
            if not images:
                self.last_status = "接口未返回图片"
                await event.send(event.plain_result("这次接口没返回图片 暂时还不能确认账号支持生图"))
                return
            stage = "发送"
            path = Path(images[0].path)
            if not path.is_file() or not 0 < path.stat().st_size <= 25 * 1024 * 1024:
                raise ValueError("invalid_image_file")
            # NapCat and AstrBot need not share filesystem paths.
            raw = await asyncio.to_thread(path.read_bytes)
            image = Image.fromBase64(base64.b64encode(raw).decode("ascii"))
            await event.send(event.chain_result([image]))
            self.last_status = "已生成并发送一张图片"
            logger.info("[LumiImage] generated and sent one image")
        except asyncio.CancelledError:
            self.last_status = "任务因插件卸载或重载取消"
            raise
        except Exception as exc:
            # A send timeout is an unknown delivery outcome, not a failed drawing.
            # Never retry automatically: QQ may still deliver the original image.
            if stage == "发送" and self._delivery_uncertain(exc):
                self.last_status = "图片已生成；发送确认超时，图片仍可能稍后送达（未自动重发）"
                logger.warning("[LumiImage] delivery unconfirmed: %s", type(exc).__name__)
                # Keep the chat quiet: delayed images must not be preceded by a
                # misleading failure. /生图状态 exposes the uncertainty on demand.
                return
            code = getattr(exc, "status_code", None)
            suffix = f" HTTP {code}" if isinstance(code, int) else ""
            reason = getattr(exc, "backend_reason", "")
            safe_reasons = {
                "invalid_value": "接口参数不兼容",
                "image_generation_user_error": "生图请求被接口拒绝",
                "server_error": "上游服务内部错误",
                "permission_denied": "接口权限不足",
                "model_not_found": "图片模型不可用",
            }
            detail = safe_reasons.get(reason, "")
            suffix += f"（{detail}）" if detail else ""
            self.last_status = f"{stage}失败 {type(exc).__name__}{suffix}"
            location = exc.__traceback__
            while location is not None and location.tb_next is not None:
                location = location.tb_next
            if location is None:
                logger.warning("[LumiImage] %s", self.last_status)
            else:
                frame = location.tb_frame.f_code
                logger.warning(
                    "[LumiImage] %s at %s:%s (%s)",
                    self.last_status,
                    Path(frame.co_filename).name,
                    location.tb_lineno,
                    frame.co_name,
                )
            if stage == "发送":
                message = "图片已生成，但发送遇到错误。可发送 /生图状态 查看状态。"
            elif isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
                message = "这次生图等待超时，尚未取得图片。可稍后重新尝试。"
            else:
                message = "这次生图未完成。可发送 /生图状态 查看状态。"
            try:
                await event.send(event.plain_result(message))
            except Exception as send_exc:
                logger.warning("[LumiImage] notification failed: %s", type(send_exc).__name__)

    @staticmethod
    def _delivery_uncertain(exc):
        if isinstance(exc, (TimeoutError, asyncio.TimeoutError, ConnectionError)):
            return True
        if type(exc).__name__ in {"NetworkError", "ApiNotAvailable"}:
            return True
        result = getattr(exc, "result", None)
        if not isinstance(result, dict):
            return False
        # NapCat wraps its native sendMsg timeout inside OneBot ActionFailed.
        # Inspect in memory only; raw error bodies may include credentials.
        details = " ".join(str(result.get(k, "")) for k in ("message", "wording", "msg", "data"))
        return any(term in details.lower() for term in ("timeout", "timed out", "超时"))

    def _start(self, event, prompt):
        if not self._allowed(event):
            return "生图目前只开放给配置中指定的私人会话"
        prompt = prompt.strip()
        if not prompt:
            return "试试 /画图 一只趴在月亮上的白猫"
        if len(prompt) > 6000:
            return "画面描述太长了 请缩短到 6000 字以内"
        if self.tasks:
            return "上一张还在画 等它完成再发下一张"
        provider = self._provider()
        if provider is None:
            return "当前 OAuth 提供商没有可用的生图接口 需要检查插件版本或提供商配置"
        self.last_status = "正在生成"
        task = asyncio.create_task(self._run(event, provider, prompt))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return "开始画了 完成后图片会直接发到这里"

    @filter.command("画图")
    async def draw_command(self, event: AstrMessageEvent):
        text = event.message_str.strip()
        prompt = text.split("画图", 1)[1].strip() if "画图" in text else ""
        yield event.plain_result(self._start(event, prompt))
        event.stop_event()

    @filter.command("生图状态")
    async def image_status(self, event: AstrMessageEvent):
        if not self._allowed(event):
            event.stop_event()
            return
        ready = "可用" if self._provider() else "不可用"
        yield event.plain_result(f"生图入口已加载\nOAuth 生图接口：{ready}\n最近状态：{self.last_status}")
        event.stop_event()

    @filter.llm_tool(name="lumi_generate_image")
    async def draw_tool(self, event: AstrMessageEvent, prompt: str) -> str:
        """用户明确要求画图、生成图片时调用，只支持文字生成一张新图，不支持修改已有图片。
        提交后图片会自动发送到当前会话，不要再次调用，不要声称图片已经生成。
        失败时如实说明，不编造图片链接；用户仅讨论能力时不要擅自生成。

        Args:
            prompt(string): 用户想要的画面描述，保留主体、风格、构图和文字要求
        """
        return self._start(event, prompt)

    async def terminate(self):
        pending = list(self.tasks)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)



