from __future__ import annotations

import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from face_resolver import (
    clean_face_label,
    extract_mface_tokens,
    extract_raw_face_texts,
    load_face_maps,
    parse_extra_face_map,
    resolve_face_token,
    strip_consumed_wake_prefix,
)


class TestFaceResolver(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sysface, cls.emoji = load_face_maps()

    def test_loaded_official_maps(self):
        self.assertGreaterEqual(len(self.sysface), 280)
        self.assertGreaterEqual(len(self.emoji), 160)
        self.assertEqual(self.sysface["119"], "勾引")
        self.assertEqual(self.sysface["178"], "斜眼笑")
        self.assertEqual(self.sysface["277"], "汪汪")
        self.assertEqual(self.sysface["476"], "不是吧")
        self.assertEqual(self.sysface["479"], "不对不对")
        self.assertEqual(self.sysface["480"], "散味儿")
        self.assertEqual(self.emoji["128522"], "嘿嘿")

    def test_resolve_known_and_custom_and_fallback(self):
        self.assertEqual(
            resolve_face_token(119, self.sysface, self.emoji),
            "[QQ表情:勾引]",
        )
        self.assertEqual(
            resolve_face_token("128522", self.sysface, self.emoji),
            "[QQ表情:嘿嘿]",
        )
        custom = parse_extra_face_map(["459=测试表情", "119=自定义勾引"])
        self.assertEqual(
            resolve_face_token(459, self.sysface, self.emoji, extra_map=custom),
            "[QQ表情:测试表情]",
        )
        self.assertEqual(
            resolve_face_token(119, self.sysface, self.emoji, extra_map=custom),
            "[QQ表情:自定义勾引]",
        )
        self.assertEqual(
            resolve_face_token(9999, self.sysface, self.emoji),
            "[QQ表情#9999]",
        )
        # Raw hint wins over static map
        self.assertEqual(
            resolve_face_token(459, self.sysface, self.emoji, raw_text="/新官方表情"),
            "[QQ表情:新官方表情]",
        )

    def test_clean_and_mface_and_raw_hints(self):
        self.assertEqual(clean_face_label("/勾引"), "勾引")
        self.assertEqual(clean_face_label("[无语]"), "无语")
        raw = {
            "message": [
                {"type": "face", "data": {"id": "459", "raw": {"faceText": "/开心果"}}},
                {"type": "mface", "data": {"summary": "[动画表情:狗头]"}},
                {"type": "mface", "data": {}},
            ]
        }
        self.assertEqual(extract_raw_face_texts(raw), {"459": "开心果"})
        self.assertEqual(
            extract_mface_tokens(raw),
            ["[QQ商城表情:动画表情:狗头]", "[QQ商城表情]"],
        )

    def test_strip_consumed_wake_prefix(self):
        self.assertEqual(
            strip_consumed_wake_prefix("lumi [QQ表情:勾引]", "lumi"),
            "[QQ表情:勾引]",
        )
        self.assertEqual(
            strip_consumed_wake_prefix("Lumi 你看 [QQ表情:斜眼笑]", "Lumi"),
            "你看 [QQ表情:斜眼笑]",
        )
        self.assertEqual(
            strip_consumed_wake_prefix("[QQ表情:勾引]", None),
            "[QQ表情:勾引]",
        )


if __name__ == "__main__":
    unittest.main()
