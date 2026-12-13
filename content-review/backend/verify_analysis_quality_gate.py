"""Offline quality gate: diagnosis degradation and reliable prompt partitions.

This entrypoint is intentionally tracked despite the legacy verify_*.py ignore rule.
It never starts the application, opens a database, or calls a model.
"""

import unittest

from deep_analysis import _build_diagnosis_context
from test_note_ai_trust import NotePromptTrustTest


class DiagnosisDegradationGate(unittest.TestCase):
    def test_four_material_diagnosis_modes(self):
        metrics = {"impressions": 100, "views": 30, "likes": 2, "saves": 1}
        body = "【页面描述】\n先列条件，再检查计算过程。"
        cover = {"cover_role": "cover", "cover_source": "official_metadata", "cover_confirmed": True}
        cases = [
            ({}, {}, "不建议强诊断"),
            ({"title": "计算检查清单"}, {}, "轻量诊断"),
            ({"title": "计算检查清单", "content": body, **metrics}, {}, "参考诊断"),
            ({"title": "计算检查清单", "content": body,
              "cover_url": "https://img.example/cover.jpg", **metrics}, cover, "完整诊断"),
        ]
        for note, source, expected in cases:
            with self.subTest(mode=expected):
                context = _build_diagnosis_context(note, {}, note.get("content", ""), 0, source)
                self.assertEqual(context["diagnosis_mode"], expected)
                self.assertFalse(context["material_evidence"]["allowedCapabilities"]["causalAttribution"])


if __name__ == "__main__":
    suite = unittest.TestSuite([
        unittest.defaultTestLoader.loadTestsFromTestCase(DiagnosisDegradationGate),
        unittest.defaultTestLoader.loadTestsFromTestCase(NotePromptTrustTest),
    ])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
