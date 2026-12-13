import json
import unittest
from unittest.mock import patch

import insight_engine


class _FakeResult:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeConn:
    """只支撑 generate_insight 开头的 SELECT name FROM accounts 查询。"""

    def __init__(self, account_name="账号甲"):
        self._row = {"name": account_name}

    def execute(self, *args, **kwargs):
        return _FakeResult(self._row)

    def close(self):
        pass


NOTE = {
    "id": 1,
    "title": "笔记A",
    "publish_date": "2026-09-20",
    "views": 500,
    "likes": 10,
    "saves": 5,
    "comments": 2,
    "content": "可靠正文内容足够长",
    "cover_url": "https://img.example/cover.jpg",
}
WEEKLY = [{"week_date": "2026-09-22", "cover_click_rate": 0.8, "views": 500}]

NOTE_SCOPE = {
    "mode": "weeks",
    "start_date": "2026-09-15",
    "end_date": "2026-09-28",
    "note_anchor": "2026-09-28",
    "missing_date_count": 0,
}
WEEKLY_SCOPE = {
    "mode": "weeks",
    "start_date": "2026-09-16",
    "end_date": "2026-09-22",
    "weekly_anchor": "2026-09-22",
}


def valid_ai_text(**overrides):
    payload = {
        "judgment": "账号本周阅读表现平稳",
        "problem": "整体阅读偏低仅500",
        "reason": "标题点击不足500次曝光转化低",
        "next_action": "下周优先验证标题方向",
    }
    payload.update(overrides)
    return json.dumps(payload, ensure_ascii=False)


class InsightEngineFlowTest(unittest.TestCase):
    def run_generate(self, notes, weekly, ai_result):
        patches = [
            patch.object(insight_engine, "_conn", return_value=_FakeConn()),
            patch.object(
                insight_engine,
                "get_note_date_scope",
                return_value=dict(NOTE_SCOPE),
            ),
            patch.object(
                insight_engine,
                "get_weekly_date_scope",
                return_value=dict(WEEKLY_SCOPE),
            ),
            patch.object(insight_engine, "fetch_notes", return_value=list(notes)),
            patch.object(
                insight_engine,
                "fetch_weekly_data",
                return_value=list(weekly),
            ),
            patch.object(insight_engine, "call_ai", return_value=ai_result),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return insight_engine.generate_insight(1, weeks=2)

    def test_no_data_returns_error_without_ai_meta(self):
        result = self.run_generate([], [], {"ok": False})

        self.assertFalse(result["ok"])
        # baseline-pinned: 现状措辞为「最近 2 周没有数据」，含「没有数据」
        self.assertIn("没有数据", result["error"])
        self.assertNotIn("ai_meta", result)
        self.assertNotIn("diagnosis", result)

    def test_valid_ai_json_ok_with_expected_truncation(self):
        long_judgment = "判断" * 30  # 60 字，截断到 35
        long_problem = "问题" * 30  # 60 字，截断到 40
        long_reason = "原因" * 20 + "阅读500"  # 47 字，截断到 80 不会触发
        long_action = "动作" * 50  # 100 字，截断到 80
        ai_result = {
            "ok": True,
            "text": valid_ai_text(
                judgment=long_judgment,
                problem=long_problem,
                reason=long_reason,
                next_action=long_action,
            ),
            "provider": "kimi",
            "model": "moonshot-v1-128k",
        }

        result = self.run_generate([NOTE], WEEKLY, ai_result)

        self.assertTrue(result["ok"])
        diagnosis = result["diagnosis"]
        for key in ("judgment", "problem", "reason", "next_action"):
            self.assertIn(key, diagnosis)
        self.assertEqual(diagnosis["judgment"], long_judgment[:35])
        self.assertEqual(len(diagnosis["judgment"]), 35)
        self.assertEqual(len(diagnosis["problem"]), 40)
        self.assertEqual(len(diagnosis["next_action"]), 80)
        # baseline-pinned: 门控会给 reason 加「待验证假设：」前缀（6 字符），属现状行为
        self.assertTrue(diagnosis["reason"].startswith("待验证假设："))
        self.assertEqual(len(diagnosis["reason"]), 6 + len(long_reason))
        self.assertEqual(result["ai_meta"]["fallback_used"], False)
        self.assertEqual(result["ai_meta"]["provider"], "kimi")
        self.assertEqual(result["date_scope"]["note_count"], 1)
        self.assertEqual(result["date_scope"]["weekly_count"], 1)

    def test_non_json_ai_text_falls_back_locally(self):
        ai_result = {
            "ok": True,
            "text": "AI 服务繁忙，请稍后再试",
            "provider": "kimi",
            "model": "moonshot-v1-128k",
        }

        result = self.run_generate([NOTE], WEEKLY, ai_result)

        self.assertTrue(result["ok"])
        self.assertIs(result["ai_meta"]["fallback_used"], True)
        expected = insight_engine._local_insight_fallback([NOTE], WEEKLY, "账号甲")
        self.assertEqual(result["diagnosis"], expected)

    def test_banned_term_json_falls_back_locally(self):
        ai_result = {
            "ok": True,
            "text": valid_ai_text(reason="建议标题改成疑问句，阅读仅500"),
            "provider": "kimi",
            "model": "moonshot-v1-128k",
        }

        result = self.run_generate([NOTE], WEEKLY, ai_result)

        self.assertTrue(result["ok"])
        self.assertIs(result["ai_meta"]["fallback_used"], True)
        expected = insight_engine._local_insight_fallback([NOTE], WEEKLY, "账号甲")
        self.assertEqual(result["diagnosis"], expected)

    def test_missing_numeric_evidence_json_falls_back_locally(self):
        ai_result = {
            "ok": True,
            "text": valid_ai_text(
                problem="整体阅读偏低",
                reason="标题点击不足，曝光转化低",
            ),
            "provider": "kimi",
            "model": "moonshot-v1-128k",
        }

        result = self.run_generate([NOTE], WEEKLY, ai_result)

        self.assertTrue(result["ok"])
        self.assertIs(result["ai_meta"]["fallback_used"], True)
        expected = insight_engine._local_insight_fallback([NOTE], WEEKLY, "账号甲")
        self.assertEqual(result["diagnosis"], expected)

    def test_gate_degradation_by_material_marks_fallback_used(self):
        # AI 返回合法 JSON 且过校验，但含材料越界词「正文承接」，门控降级为本地兜底，
        # 降级内容必须标记 fallback_used=True，否则前端会误标「DeepSeek Pro 已生成」。
        ai_result = {
            "ok": True,
            "text": valid_ai_text(
                problem="正文承接差导致阅读仅500",
            ),
            "provider": "kimi",
            "model": "moonshot-v1-128k",
        }

        result = self.run_generate([NOTE], WEEKLY, ai_result)

        self.assertTrue(result["ok"])
        self.assertIs(result["ai_meta"]["fallback_used"], True)
        expected = insight_engine._local_insight_fallback([NOTE], WEEKLY, "账号甲")
        self.assertEqual(result["diagnosis"], expected)


if __name__ == "__main__":
    unittest.main()
