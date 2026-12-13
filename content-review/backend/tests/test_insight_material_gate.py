import unittest

from insight_engine import _gate_insight_by_material, _local_insight_fallback, generate_actions


class InsightMaterialGateTest(unittest.TestCase):
    def test_metrics_and_titles_only_create_candidate_hypotheses(self):
        notes = [
            {"id": 1, "title": "五年级计算", "views": 20, "likes": 1, "saves": 0, "comments": 0, "content": ""},
            {"id": 2, "title": "数学错题", "views": 30, "likes": 2, "saves": 1, "comments": 0, "content": "#数学"},
        ]
        diagnosis = _local_insight_fallback(notes, [], "测试账号")
        text = " ".join(diagnosis.values())
        self.assertIn("待验证", text)
        self.assertNotIn("封面设计或标题关键词", text)
        self.assertNotIn("正文承接", text)

    def test_actions_do_not_invent_body_or_cover_causes(self):
        notes = [{"title": "数学错题", "views": 30, "likes": 2, "saves": 1, "comments": 0, "content": ""}]
        actions = generate_actions(notes, [], {})
        text = " ".join(item["title"] + item["desc"] for item in actions)
        self.assertIn("待验证", text)
        self.assertNotIn("CTA", text)
        self.assertNotIn("爆款", text)
        self.assertNotIn("封面导致", text)

    def test_ai_like_operating_diagnosis_is_downgraded_to_candidate(self):
        notes = [{"title": "数学错题", "views": 30, "likes": 2, "saves": 1, "comments": 0, "content": ""}]
        unsafe = {
            "judgment": "阅读偏低",
            "problem": "正文承接差",
            "reason": "封面设计导致点击低",
            "next_action": "增加 CTA",
        }
        cleaned, degraded = _gate_insight_by_material(unsafe, notes, [])
        self.assertTrue(degraded)
        text = " ".join(cleaned.values())
        self.assertIn("待验证", text)
        self.assertNotIn("正文承接差", text)
        self.assertNotIn("封面设计导致", text)
        self.assertNotIn("CTA", text)


if __name__ == "__main__":
    unittest.main()
