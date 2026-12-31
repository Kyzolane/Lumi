from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_MOD_PATH = Path(__file__).resolve().parent.parent / "follow_tracker.py"
_SPEC = importlib.util.spec_from_file_location("follow_tracker", _MOD_PATH)
assert _SPEC and _SPEC.loader
_MOD = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _MOD
_SPEC.loader.exec_module(_MOD)

MentionFollowTracker = _MOD.MentionFollowTracker
classify_group_message = _MOD.classify_group_message


def test_bare_at_then_same_user_followup_wakes():
    tracker = MentionFollowTracker(ttl_seconds=60.0)

    # 1. 欧阳晟 sends bare @Lumi
    act1 = classify_group_message(
        self_id="2303810493",
        message_str="",
        consumed_wake_prefix=None,
        is_at_or_wake_command=True,
        has_at_self=True,
        has_at_other=False,
        has_reply=False,
        reply_sender_id=None,
        has_media=False,
        is_command=False,
    )
    assert act1 == "arm_at"
    tracker.arm("g1", "u_ouyang", trigger_kind="at", now=100.0)

    # 2. Another group member speaks -> must NOT hijack or clear 欧阳晟's window
    assert tracker.consume_if_active("g1", "u_other", now=103.0) is None
    assert tracker.has_active("g1", "u_ouyang", now=103.0)

    # 3. 欧阳晟 sends "想你了" 6 seconds later -> wakes once and consumes
    act2 = classify_group_message(
        self_id="2303810493",
        message_str="想你了",
        consumed_wake_prefix=None,
        is_at_or_wake_command=False,
        has_at_self=False,
        has_at_other=False,
        has_reply=False,
        reply_sender_id=None,
        has_media=False,
        is_command=False,
    )
    assert act2 == "followup_candidate"
    res = tracker.consume_if_active("g1", "u_ouyang", now=106.0)
    assert res == (6.0, "at")

    # 4. Subsequent unrelated message from 欧阳晟 must NOT auto-wake again
    assert tracker.consume_if_active("g1", "u_ouyang", now=108.0) is None


def test_bare_at_then_image_only_followup_wakes():
    act = classify_group_message(
        self_id="2303810493",
        message_str="",
        consumed_wake_prefix=None,
        is_at_or_wake_command=False,
        has_at_self=False,
        has_at_other=False,
        has_reply=False,
        reply_sender_id=None,
        has_media=True,
        is_command=False,
    )
    assert act == "followup_candidate"


def test_bare_name_prefix_arms_but_bare_slash_does_not():
    act_lumi = classify_group_message(
        self_id="2303810493",
        message_str="",
        consumed_wake_prefix="Lumi",
        is_at_or_wake_command=True,
        has_at_self=False,
        has_at_other=False,
        has_reply=False,
        reply_sender_id=None,
        has_media=False,
        is_command=False,
    )
    assert act_lumi == "arm_prefix"

    act_slash = classify_group_message(
        self_id="2303810493",
        message_str="",
        consumed_wake_prefix="/",
        is_at_or_wake_command=True,
        has_at_self=False,
        has_at_other=False,
        has_reply=False,
        reply_sender_id=None,
        has_media=False,
        is_command=False,
    )
    assert act_slash == "ignore"


def test_at_other_or_reply_other_does_not_hijack():
    act_at_other = classify_group_message(
        self_id="2303810493",
        message_str="？你把她吃了",
        consumed_wake_prefix=None,
        is_at_or_wake_command=False,
        has_at_self=False,
        has_at_other=True,
        has_reply=False,
        reply_sender_id=None,
        has_media=False,
        is_command=False,
    )
    assert act_at_other == "skip_other_target"

    act_reply_other = classify_group_message(
        self_id="2303810493",
        message_str="哈哈哈",
        consumed_wake_prefix=None,
        is_at_or_wake_command=False,
        has_at_self=False,
        has_at_other=False,
        has_reply=True,
        reply_sender_id="869800068",
        has_media=False,
        is_command=False,
    )
    assert act_reply_other == "skip_other_target"


def test_normal_at_with_text_clears_stale_pending():
    act = classify_group_message(
        self_id="2303810493",
        message_str="今晚吃啥",
        consumed_wake_prefix=None,
        is_at_or_wake_command=True,
        has_at_self=True,
        has_at_other=False,
        has_reply=False,
        reply_sender_id=None,
        has_media=False,
        is_command=False,
    )
    assert act == "clear"


def test_expiry_and_capacity_bounds():
    tracker = MentionFollowTracker(ttl_seconds=60.0, max_entries=16)
    tracker.arm("g1", "u1", now=10.0)
    assert tracker.consume_if_active("g1", "u1", now=70.1) is None

    for i in range(25):
        tracker.arm("g1", f"u{i}", now=100.0 + i)
    assert len(tracker._pending) <= 16
    assert not tracker.has_active("g1", "u0", now=125.0)
    assert tracker.has_active("g1", "u24", now=125.0)
