from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star

_MAX_SEEN_CACHE = 5000
_MIN_SETTLE_SECONDS = 3.0
_MIN_GLOBAL_API_GAP_SECONDS = 2.0
_MAX_IMMEDIATE_GAP_SPAN = 20
_IGNORED_SENDERS = frozenset({"2854196310"})  # QQ 管家


@dataclass
class TargetState:
    chat_type: str  # "group" or "private"
    target_id: int
    last_msg_id: int | None = None
    last_seq: int | None = None
    last_active_ts: float = 0.0
    last_polled_ts: float = 0.0
    seeded: bool = False


def parse_positive_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        num = int(str(val).strip())
        return num if num > 0 else None
    except (TypeError, ValueError):
        return None


def parse_any_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        return int(str(val).strip())
    except (TypeError, ValueError):
        return None


def parse_id_list(raw: Any) -> list[int]:
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    seen: set[int] = set()
    for item in raw:
        num = parse_positive_int(item)
        if num is not None and num not in seen:
            seen.add(num)
            out.append(num)
    return out


def extract_seq(msg: dict[str, Any]) -> int | None:
    for key in ("message_seq", "real_seq", "seq"):
        seq = parse_positive_int(msg.get(key))
        if seq is not None:
            return seq
    return None


def is_group_message_addressed(msg: dict[str, Any], self_id: int) -> bool:
    """Return True if a group message @mentions self_id, replies, or starts with /."""
    segments = msg.get("message")
    if not isinstance(segments, list):
        return False
    self_str = str(self_id)
    first_text = ""
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        seg_type = seg.get("type")
        data = seg.get("data") if isinstance(seg.get("data"), dict) else {}
        if seg_type == "at" and str(data.get("qq", "")).strip() == self_str:
            return True
        if seg_type == "reply":
            return True
        if seg_type == "text" and not first_text:
            first_text = str(data.get("text", "")).strip()
    if first_text.startswith("/"):
        return True
    return False


def normalize_onebot_payload(
    msg: dict[str, Any],
    *,
    chat_type: str,
    target_id: int,
    self_id: int,
) -> dict[str, Any] | None:
    """Restore fields stripped by SnowLuma's sanitizeMessageEventForApi."""
    if not isinstance(msg, dict):
        return None
    segments = msg.get("message")
    if not isinstance(segments, list):
        return None

    sender_raw = msg.get("sender")
    sender = dict(sender_raw) if isinstance(sender_raw, dict) else {}
    sender_id = parse_positive_int(msg.get("user_id")) or parse_positive_int(
        sender.get("user_id")
    )
    if sender_id is None:
        return None
    sender["user_id"] = sender_id
    sender.setdefault("nickname", str(sender_id))

    msg_id = parse_any_int(msg.get("message_id"))
    if msg_id is None:
        msg_id = parse_any_int(msg.get("real_id"))
    if msg_id is None:
        return None

    payload = dict(msg)
    payload["post_type"] = "message"
    payload["self_id"] = int(self_id)
    payload["message_type"] = "group" if chat_type == "group" else "private"
    payload["sub_type"] = payload.get("sub_type") or (
        "normal" if chat_type == "group" else "friend"
    )
    payload["user_id"] = sender_id
    payload["sender"] = sender
    payload["message_id"] = msg_id
    payload["time"] = int(payload.get("time") or int(time.time()))
    if chat_type == "group":
        payload["group_id"] = int(target_id)
    payload["_lumi_gap_recovered"] = True
    return payload


def preview_message(msg: dict[str, Any]) -> str:
    raw = str(msg.get("raw_message") or "").strip()
    if raw:
        return raw[:60]
    segs = msg.get("message")
    if isinstance(segs, list):
        parts = []
        for s in segs:
            if not isinstance(s, dict):
                continue
            t = s.get("type")
            d = s.get("data") if isinstance(s.get("data"), dict) else {}
            if t == "text":
                parts.append(str(d.get("text", "")))
            elif t == "at":
                parts.append(f"@{d.get('qq', '')}")
            else:
                parts.append(f"[{t}]")
        return "".join(parts).strip()[:60]
    return ""


class LumiGapRecovery(Star):
    """Recover messages missed by SnowLuma's native MSF hook via read-only history APIs."""

    def __init__(self, context: Context, config: dict[str, Any] | None = None):
        super().__init__(context)
        self.config = config or {}
        self._startup_ts: float = time.time()
        self._self_id: int | None = None
        self._targets: dict[tuple[str, int], TargetState] = {}
        self._seen_msg_ids: OrderedDict[str, float] = OrderedDict()
        self._seen_seqs: OrderedDict[tuple[str, int, int], float] = OrderedDict()
        self._poll_task: asyncio.Task[None] | None = None
        self._backfill_tasks: set[asyncio.Task[None]] = set()
        self._api_lock = asyncio.Lock()
        self._last_api_call_ts: float = 0.0
        self._stopping: bool = False

        # Telemetry
        self._poll_count: int = 0
        self._recovered_count: int = 0
        self._last_recovered_info: str = "无"
        self._last_error: str = "无"

    async def initialize(self) -> None:
        self._ensure_poller_started()

    async def terminate(self) -> None:
        self._stopping = True
        if self._poll_task and not self._poll_task.done():
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
        for task in list(self._backfill_tasks):
            if not task.done():
                task.cancel()
        if self._backfill_tasks:
            await asyncio.gather(*self._backfill_tasks, return_exceptions=True)
        self._backfill_tasks.clear()
        logger.info("[GapRecovery] 漏消息补抓插件已安全停止")

    # ── Config helpers ──

    @property
    def enabled(self) -> bool:
        return bool(self.config.get("enabled", True))

    @property
    def poll_interval(self) -> int:
        return max(10, min(300, int(self.config.get("poll_interval_seconds", 20) or 20)))

    @property
    def active_window(self) -> int:
        return max(60, min(86400, int(self.config.get("active_window_seconds", 1800) or 1800)))

    @property
    def max_recovery_age(self) -> int:
        return max(30, min(1800, int(self.config.get("max_recovery_age_seconds", 180) or 180)))

    @property
    def fetch_count(self) -> int:
        return max(3, min(20, int(self.config.get("fetch_count", 8) or 8)))

    @property
    def only_recover_group_addressed(self) -> bool:
        return bool(self.config.get("only_recover_group_addressed", True))

    # ── Cache helpers ──

    def _mark_seen(
        self,
        msg_id: Any,
        chat_type: str | None = None,
        target_id: int | None = None,
        seq: int | None = None,
    ) -> None:
        now = time.time()
        if msg_id not in (None, ""):
            key = str(msg_id)
            self._seen_msg_ids[key] = now
            self._seen_msg_ids.move_to_end(key)
            while len(self._seen_msg_ids) > _MAX_SEEN_CACHE:
                self._seen_msg_ids.popitem(last=False)
        if chat_type and target_id and seq and seq > 0:
            skey = (chat_type, int(target_id), int(seq))
            self._seen_seqs[skey] = now
            self._seen_seqs.move_to_end(skey)
            while len(self._seen_seqs) > _MAX_SEEN_CACHE:
                self._seen_seqs.popitem(last=False)

    def _is_seen(
        self,
        msg_id: Any,
        chat_type: str,
        target_id: int,
        seq: int | None,
    ) -> bool:
        if msg_id not in (None, "") and str(msg_id) in self._seen_msg_ids:
            return True
        if seq and seq > 0 and (chat_type, int(target_id), int(seq)) in self._seen_seqs:
            return True
        return False

    def _get_or_create_target(self, chat_type: str, target_id: int) -> TargetState:
        key = (chat_type, int(target_id))
        state = self._targets.get(key)
        if state is None:
            state = TargetState(chat_type=chat_type, target_id=int(target_id))
            self._targets[key] = state
        return state

    # ── Platform adapter discovery ──

    def _find_aiocqhttp_adapter(self) -> Any:
        pm = getattr(self.context, "platform_manager", None)
        if pm is None or not hasattr(pm, "get_insts"):
            return None
        for inst in pm.get_insts():
            try:
                if inst.meta().name == "aiocqhttp":
                    return inst
            except Exception:
                continue
        return None

    def _ensure_poller_started(self) -> None:
        if self._stopping:
            return
        if self._poll_task is not None and not self._poll_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._poll_task = loop.create_task(self._poll_loop(), name="lumi_gap_recovery_poller")
        logger.info(
            f"[GapRecovery] 后台巡检已启动 (interval={self.poll_interval}s, "
            f"active_window={self.active_window}s, max_age={self.max_recovery_age}s)"
        )

    # ── Passive event observers ──

    @filter.event_message_type(filter.EventMessageType.ALL, priority=100)
    async def on_any_message(self, event: AstrMessageEvent) -> None:
        if event.get_platform_name() != "aiocqhttp":
            return
        self._ensure_poller_started()

        msg_obj = getattr(event, "message_obj", None)
        raw = getattr(msg_obj, "raw_message", None) if msg_obj else None
        raw_dict = raw if isinstance(raw, dict) else {}

        self_id = parse_positive_int(
            getattr(msg_obj, "self_id", None) or raw_dict.get("self_id")
        )
        if self_id:
            self._self_id = self_id

        group_id = parse_positive_int(event.get_group_id())
        sender_id = parse_positive_int(event.get_sender_id())
        chat_type = "group" if group_id else "private"
        target_id = group_id if group_id else sender_id
        if not target_id:
            return

        msg_id = parse_any_int(
            getattr(msg_obj, "message_id", None) or raw_dict.get("message_id")
        )
        seq = extract_seq(raw_dict)
        self._mark_seen(msg_id, chat_type, target_id, seq)

        state = self._get_or_create_target(chat_type, target_id)
        now = time.time()
        state.last_active_ts = now
        state.seeded = True

        # Detect immediate group seq jump on live traffic
        is_recovered = bool(raw_dict.get("_lumi_gap_recovered"))
        if (
            self.enabled
            and not is_recovered
            and chat_type == "group"
            and seq is not None
            and state.last_seq is not None
            and state.last_msg_id is not None
            and 1 < (seq - state.last_seq) <= _MAX_IMMEDIATE_GAP_SPAN
        ):
            missing_span = seq - state.last_seq - 1
            anchor_id = state.last_msg_id
            fetch_n = min(seq - state.last_seq + 1, self.fetch_count)
            logger.info(
                f"[GapRecovery] 检测到群 {target_id} seq 跳号 "
                f"({state.last_seq} -> {seq}, 疑似漏 {missing_span} 条)，立即补拉"
            )
            self._spawn_backfill(state, anchor_msg_id=anchor_id, count=fetch_n)

        if seq is not None:
            if state.last_seq is None or seq >= state.last_seq:
                state.last_seq = seq
                if msg_id is not None:
                    state.last_msg_id = msg_id
        elif msg_id is not None:
            state.last_msg_id = msg_id

    @filter.after_message_sent()
    async def on_bot_sent(self, event: AstrMessageEvent, *_args: Any) -> None:
        if event.get_platform_name() != "aiocqhttp":
            return
        self._ensure_poller_started()
        group_id = parse_positive_int(event.get_group_id())
        sender_id = parse_positive_int(event.get_sender_id())
        chat_type = "group" if group_id else "private"
        target_id = group_id if group_id else sender_id
        if not target_id:
            return
        state = self._get_or_create_target(chat_type, target_id)
        state.last_active_ts = time.time()

    # ── Admin command ──

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("gap_status")
    async def cmd_gap_status(self, event: AstrMessageEvent):
        """查看 SnowLuma 漏消息补抓插件状态"""
        now = time.time()
        active_cnt = sum(
            1
            for s in self._targets.values()
            if (now - s.last_active_ts) <= self.active_window
        )
        yield event.plain_result(
            f"GapRecovery 状态：{'开启' if self.enabled else '关闭'}\n"
            f"活跃目标：{active_cnt} / 已追踪：{len(self._targets)}\n"
            f"累计巡检：{self._poll_count} 次 | 累计补抓：{self._recovered_count} 条\n"
            f"最近补抓：{self._last_recovered_info}\n"
            f"最近异常：{self._last_error}"
        )

    # ── Background polling & backfill ──

    def _spawn_backfill(
        self,
        state: TargetState,
        *,
        anchor_msg_id: int | None,
        count: int,
    ) -> None:
        if self._stopping:
            return
        task = asyncio.create_task(
            self._poll_target(state, anchor_msg_id=anchor_msg_id, count=count),
            name=f"gap_backfill_{state.chat_type}_{state.target_id}",
        )
        self._backfill_tasks.add(task)
        task.add_done_callback(self._backfill_tasks.discard)

    def _collect_due_targets(self, now: float) -> list[TargetState]:
        watch_groups = set(parse_id_list(self.config.get("watch_groups", [])))
        watch_friends = set(parse_id_list(self.config.get("watch_friends", [])))
        for gid in watch_groups:
            self._get_or_create_target("group", gid)
        for uid in watch_friends:
            self._get_or_create_target("private", uid)

        interval = self.poll_interval
        window = self.active_window
        due: list[TargetState] = []
        for (chat_type, target_id), state in list(self._targets.items()):
            is_watched = (
                (chat_type == "group" and target_id in watch_groups)
                or (chat_type == "private" and target_id in watch_friends)
            )
            is_active = state.last_active_ts > 0 and (now - state.last_active_ts) <= window
            if not (is_active or is_watched):
                continue
            if (now - state.last_polled_ts) < interval:
                continue
            due.append(state)
        # Poll most recently active targets first
        due.sort(key=lambda s: s.last_active_ts, reverse=True)
        return due

    async def _poll_loop(self) -> None:
        try:
            await asyncio.sleep(5.0)
            while not self._stopping:
                try:
                    if self.enabled:
                        due = self._collect_due_targets(time.time())
                        for state in due:
                            if self._stopping or not self.enabled:
                                break
                            await self._poll_target(state)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self._last_error = f"poll_loop: {exc}"
                    logger.warning(f"[GapRecovery] 巡检异常: {exc}")
                await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            return

    async def _call_history_api(
        self,
        adapter: Any,
        action: str,
        params: dict[str, Any],
    ) -> list[dict[str, Any]] | None:
        bot = adapter.get_client() if hasattr(adapter, "get_client") else None
        if bot is None:
            return None
        async with self._api_lock:
            now = time.time()
            wait = _MIN_GLOBAL_API_GAP_SECONDS - (now - self._last_api_call_ts)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_api_call_ts = time.time()
            try:
                api = getattr(bot, "api", bot)
                resp = await asyncio.wait_for(
                    api.call_action(action, **params),
                    timeout=10.0,
                )
            except Exception as exc:
                self._last_error = f"{action}({params}): {exc}"
                logger.debug(f"[GapRecovery] 调用 {action} 失败: {exc}")
                return None

        if isinstance(resp, dict):
            msgs = resp.get("messages")
            if isinstance(msgs, list):
                return [m for m in msgs if isinstance(m, dict)]
        elif isinstance(resp, list):
            return [m for m in resp if isinstance(m, dict)]
        return None

    async def _resolve_self_id(self, adapter: Any) -> int | None:
        if self._self_id:
            return self._self_id
        bot = adapter.get_client() if hasattr(adapter, "get_client") else None
        if bot is None:
            return None
        try:
            api = getattr(bot, "api", bot)
            info = await asyncio.wait_for(api.call_action("get_login_info"), timeout=5.0)
            if isinstance(info, dict):
                uid = parse_positive_int(info.get("user_id"))
                if uid:
                    self._self_id = uid
                    return uid
        except Exception:
            pass
        return None

    async def _poll_target(
        self,
        state: TargetState,
        *,
        anchor_msg_id: int | None = None,
        count: int | None = None,
    ) -> int:
        adapter = self._find_aiocqhttp_adapter()
        if adapter is None:
            return 0
        self_id = await self._resolve_self_id(adapter)
        if not self_id:
            return 0

        state.last_polled_ts = time.time()
        self._poll_count += 1
        want = count or self.fetch_count
        seed_only = not state.seeded

        messages: list[dict[str, Any]] | None = None
        if state.chat_type == "group":
            use_anchor = anchor_msg_id if anchor_msg_id is not None else state.last_msg_id
            if use_anchor is not None and not seed_only:
                messages = await self._call_history_api(
                    adapter,
                    "get_group_msg_history",
                    {
                        "group_id": state.target_id,
                        "message_id": int(use_anchor),
                        "count": want,
                        "reverse_order": False,
                    },
                )
            if messages is None:
                messages = await self._call_history_api(
                    adapter,
                    "get_group_msg_history",
                    {"group_id": state.target_id, "count": want},
                )
        else:
            messages = await self._call_history_api(
                adapter,
                "get_friend_msg_history",
                {"user_id": state.target_id, "count": want},
            )

        if not messages:
            return 0

        # Sort chronologically (oldest -> newest)
        messages.sort(
            key=lambda m: (
                int(m.get("time") or 0),
                extract_seq(m) or 0,
            )
        )

        if seed_only:
            for msg in messages:
                mid = parse_any_int(msg.get("message_id")) or parse_any_int(msg.get("real_id"))
                seq = extract_seq(msg)
                self._mark_seen(mid, state.chat_type, state.target_id, seq)
                if seq is not None and (state.last_seq is None or seq >= state.last_seq):
                    state.last_seq = seq
                    if mid is not None:
                        state.last_msg_id = mid
                elif mid is not None and state.last_msg_id is None:
                    state.last_msg_id = mid
            state.seeded = True
            return 0

        now = time.time()
        recovered_here = 0
        for msg in messages:
            mid = parse_any_int(msg.get("message_id")) or parse_any_int(msg.get("real_id"))
            seq = extract_seq(msg)
            msg_time = int(msg.get("time") or 0)
            is_unsettled = msg_time > 0 and (now - msg_time) < _MIN_SETTLE_SECONDS

            if not self._should_recover(msg, state, self_id=self_id, now=now):
                if not is_unsettled:
                    self._mark_seen(mid, state.chat_type, state.target_id, seq)
                    if seq is not None and (state.last_seq is None or seq >= state.last_seq):
                        state.last_seq = seq
                        if mid is not None:
                            state.last_msg_id = mid
                    elif state.chat_type == "private" and mid is not None:
                        state.last_msg_id = mid
                continue

            if seq is not None and (state.last_seq is None or seq >= state.last_seq):
                state.last_seq = seq
                if mid is not None:
                    state.last_msg_id = mid
            elif state.chat_type == "private" and mid is not None:
                state.last_msg_id = mid

            payload = normalize_onebot_payload(
                msg,
                chat_type=state.chat_type,
                target_id=state.target_id,
                self_id=self_id,
            )
            if payload is None:
                self._mark_seen(mid, state.chat_type, state.target_id, seq)
                continue

            # Mark seen BEFORE injecting to guarantee zero duplicate replay
            self._mark_seen(payload["message_id"], state.chat_type, state.target_id, seq)
            ok = await self._inject_event(adapter, payload)
            if ok:
                recovered_here += 1
                self._recovered_count += 1
                preview = preview_message(payload)
                self._last_recovered_info = (
                    f"{state.chat_type}:{state.target_id} seq={seq or '-'} "
                    f"from={payload['user_id']} '{preview}'"
                )
                logger.info(
                    f"[GapRecovery] ✅ 补抓并注入漏收消息: {self._last_recovered_info}"
                )
        return recovered_here

    def _should_recover(
        self,
        msg: dict[str, Any],
        state: TargetState,
        *,
        self_id: int,
        now: float,
    ) -> bool:
        mid = parse_any_int(msg.get("message_id")) or parse_any_int(msg.get("real_id"))
        seq = extract_seq(msg)
        if mid is None:
            return False
        if self._is_seen(mid, state.chat_type, state.target_id, seq):
            return False

        sender_raw = msg.get("sender")
        sender_id = parse_positive_int(msg.get("user_id")) or (
            parse_positive_int(sender_raw.get("user_id"))
            if isinstance(sender_raw, dict)
            else None
        )
        if sender_id is None:
            return False
        if sender_id == self_id or str(sender_id) in _IGNORED_SENDERS:
            return False

        msg_time = int(msg.get("time") or 0)
        if msg_time <= 0:
            return False
        if msg_time < self._startup_ts - 5:
            return False
        age = now - msg_time
        if age < _MIN_SETTLE_SECONDS or age > self.max_recovery_age:
            return False

        if state.chat_type == "group" and self.only_recover_group_addressed:
            if not is_group_message_addressed(msg, self_id):
                return False

        return True

    async def _inject_event(self, adapter: Any, payload: dict[str, Any]) -> bool:
        try:
            from aiocqhttp import Event
        except Exception as exc:
            self._last_error = f"import aiocqhttp: {exc}"
            logger.error(f"[GapRecovery] 无法导入 aiocqhttp.Event: {exc}")
            return False

        ev = Event.from_payload(payload)
        if ev is None:
            logger.warning(f"[GapRecovery] 构造 OneBot Event 失败: keys={list(payload.keys())}")
            return False
        try:
            abm = await adapter.convert_message(ev)
            if abm is None:
                return False
            await adapter.handle_msg(abm)
            return True
        except Exception as exc:
            self._last_error = f"inject_event: {exc}"
            logger.error(f"[GapRecovery] 注入补抓事件失败: {exc}", exc_info=True)
            return False
