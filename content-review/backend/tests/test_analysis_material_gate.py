import json
import unittest
from unittest.mock import MagicMock, patch

import deep_analysis


def _structured_overreach():
    return {
        "diagnosis_mode": "完整诊断",
        "overall": {"grade": "C", "label": "待复盘", "summary": "正文结构松散，封面主体不突出"},
        "dimensions": [
            {"key": "topic", "label": "选题", "grade": "B", "data_points": ["阅读 20"], "content_points": ["正文围绕痛点展开"], "action_points": ["继续验证选题"], "examples": []},
            {"key": "title", "label": "标题", "grade": "B", "data_points": ["标题共 12 字"], "content_points": ["标题含具体年级"], "action_points": ["测试标题方向"], "examples": []},
            {"key": "cover", "label": "封面", "grade": "C", "data_points": ["封面点击低"], "content_points": ["颜色和排版不够突出"], "action_points": ["提高对比度"], "examples": []},
            {"key": "structure", "label": "正文结构", "grade": "C", "data_points": ["结构松散"], "content_points": ["CTA 无效"], "action_points": ["强化结尾 CTA"], "examples": []},
        ],
        "title_rewrites": ["五年级计算总错先查这点"],
    }


class AnalysisMaterialGateTest(unittest.TestCase):
    def test_context_uses_material_evidence(self):
        note = {
            "title": "只有标签",
            "content": "【话题标签】\n#数学",
            "cover_url": "https://img.example/candidate.jpg",
            "views": 20,
            "likes": 1,
            "saves": 0,
            "comments": 0,
        }
        context = deep_analysis._build_diagnosis_context(note, {}, note["content"], 1)
        self.assertFalse(context["has_body"])
        self.assertFalse(context["has_cover"])
        self.assertEqual(context["material_evidence"]["materialLevel"], "M0")

    def test_quality_gate_cleans_body_and_cover_overreach(self):
        note = {"title": "只有标签", "content": "#数学", "cover_url": "https://img.example/a.jpg"}
        context = deep_analysis._build_diagnosis_context(note, {}, note["content"], 1)
        cleaned = deep_analysis._gate_structured_by_material(_structured_overreach(), context)
        dimensions = {item["key"]: item for item in cleaned["dimensions"]}
        self.assertEqual(dimensions["structure"]["grade"], "待补")
        self.assertEqual(dimensions["cover"]["grade"], "待补")
        rendered = json.dumps(cleaned, ensure_ascii=False)
        self.assertNotIn("结构松散", rendered)
        self.assertNotIn("主体不突出", rendered)
        self.assertNotIn("CTA 无效", rendered)

    @patch.object(deep_analysis, "run_ai_task")
    @patch.object(deep_analysis, "_download_images_from_urls")
    @patch.object(deep_analysis, "_get_account_recent_stats", return_value={"weeks": 4, "note_count": 1})
    @patch.object(deep_analysis, "_find_account_style", return_value="")
    @patch.object(deep_analysis, "_load_ai_config", return_value={})
    @patch.object(deep_analysis, "_get_account_name", return_value="测试账号")
    @patch.object(deep_analysis.os.path, "exists", return_value=True)
    @patch.object(deep_analysis, "_conn")
    def test_fake_ai_overreach_is_cleaned_and_api_shape_stays_compatible(
        self,
        mock_conn,
        _exists,
        _account_name,
        _config,
        _style,
        _recent,
        download_images,
        run_ai_task,
    ):
        note = {
            "id": 1,
            "account_id": 2,
            "title": "只有标签",
            "content": "【话题标签】\n#数学",
            "content_type": "图文",
            "cover_url": "https://img.example/candidate.jpg",
            "views": 20,
            "likes": 1,
            "saves": 0,
            "comments": 0,
        }
        connection = MagicMock()
        connection.execute.return_value.fetchone.return_value = note
        mock_conn.return_value = connection
        run_ai_task.return_value = {
            "ok": True,
            "content": json.dumps(_structured_overreach(), ensure_ascii=False),
            "provider": "fake",
            "model": "fake-model",
        }

        result = deep_analysis.analyze_note(2, 1, note["content"], images=None)

        self.assertTrue(result["ok"])
        self.assertTrue({"text", "structured", "model", "ai_meta", "data_snapshot"}.issubset(result))
        self.assertEqual(result["ai_meta"]["material_evidence"]["materialLevel"], "M0")
        dimensions = {item["key"]: item for item in result["structured"]["dimensions"]}
        self.assertEqual(dimensions["structure"]["grade"], "待补")
        self.assertEqual(dimensions["cover"]["grade"], "待补")
        download_images.assert_not_called()


if __name__ == "__main__":
    unittest.main()
