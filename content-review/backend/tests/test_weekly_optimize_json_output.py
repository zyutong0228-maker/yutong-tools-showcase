#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import weekly_optimize


def make_body():
    return SimpleNamespace(
        scope="single",
        reportMarkdown=(
            "# 示例账号A 运营周报\n"
            "## 关键数据\n"
            "- 发布 6 篇，总阅读 439，互动率 3.4%\n"
        ),
        period=SimpleNamespace(label="2026-06-22 至 2026-06-28"),
        accounts=["示例账号A"],
        style="直接",
        modules=[],
        metadata={},
    )


def make_structured(markdown_export):
    return {
        "goal": "复盘本周内容表现",
        "overallJudgement": "本周发布 6 篇，总阅读 439，互动率 3.4%，整体待提升。",
        "evidence": ["本周发布 6 篇，总阅读 439，互动率 3.4%"],
        "rootCauses": ["高表现内容与选题人群匹配更强"],
        "accountDiagnosis": [
            {
                "account": "示例账号A",
                "status": "待提升",
                "strengths": ["有稳定发布"],
                "problems": ["互动率偏低"],
                "evidence": "本周发布 6 篇，总阅读 439，互动率 3.4%",
            }
        ],
        "contentDiagnosis": ["低阅读内容需要重做标题和封面承接"],
        "hotContentReasons": ["高表现内容绑定真实痛点"],
        "topicOpportunities": ["测试幼小衔接真实案例选题"],
        "riskAccounts": [],
        "nextActions": [
            {
                "priority": "高",
                "targetAccount": "示例账号A",
                "action": "复用高阅读标题结构做 2 篇新内容",
                "expectedOutcome": "验证标题结构是否能提升阅读",
            }
        ],
        "resourceAllocation": ["加码真实案例内容，暂缓泛教育观点内容"],
        "validationMetrics": ["下周用阅读、收藏、评论验证判断"],
        "markdownExport": markdown_export,
    }


class WeeklyOptimizeJsonOutputTest(unittest.TestCase):
    def test_weekly_ai_requests_deepseek_json_output_and_8192_tokens(self):
        calls = []

        def fake_run_ai_task(task_name, messages, **kwargs):
            calls.append({
                "task_name": task_name,
                "messages": messages,
                **kwargs,
            })
            return {"ok": True, "content": "{}"}

        with patch.object(weekly_optimize, "run_ai_task", side_effect=fake_run_ai_task):
            weekly_optimize._run_weekly_ai("prompt")

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["task_name"], "weekly_optimize")
        self.assertEqual(calls[0]["max_tokens"], 8192)
        self.assertEqual(calls[0]["response_format"], {"type": "json_object"})

    def test_prompt_contains_strict_json_output_constraints(self):
        prompt = weekly_optimize._build_unified_prompt(
            "single",
            "optimize",
            "# 周报\n发布 6 篇，总阅读 439",
            {"account": "示例账号A"},
        )

        self.assertIn("只输出合法 JSON", prompt)
        self.assertIn("不要输出 Markdown 代码围栏", prompt)
        self.assertIn("不要输出解释文字", prompt)
        self.assertIn("JSON 外的任何前后缀", prompt)
        self.assertIn("JSON 字符串合法转义", prompt)
        self.assertIn("markdownExport", prompt)

    def test_empty_ai_content_returns_explicit_failure_without_parsing(self):
        with patch.object(
            weekly_optimize,
            "_run_weekly_ai",
            return_value={"ok": True, "content": "   "},
        ), patch.object(weekly_optimize, "_parse_trusted_output") as parse_mock:
            result = weekly_optimize.optimize_weekly_report(make_body())

        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "AI 返回空内容，未能生成结构化周报")
        parse_mock.assert_not_called()

    def test_json_parse_failure_stays_failed(self):
        with patch.object(
            weekly_optimize,
            "_run_weekly_ai",
            return_value={"ok": True, "content": '{"goal": "缺少逗号" "bad": true}'},
        ), patch.object(weekly_optimize, "_write_postprocess_log"):
            result = weekly_optimize.optimize_weekly_report(make_body())

        self.assertFalse(result["success"])
        self.assertIn("AI 返回的结构化结果解析失败", result["error"])

    def test_legacy_structured_output_is_rejected_by_trusted_schema(self):
        weak_markdown = "# 账号名 运营周报\n\n## 只有一个模块\n缺少必需模块。"

        with patch.object(
            weekly_optimize,
            "_run_weekly_ai",
            return_value={
                "ok": True,
                "content": json.dumps(make_structured(weak_markdown), ensure_ascii=False),
            },
        ), patch.object(weekly_optimize, "_write_postprocess_log"):
            result = weekly_optimize.optimize_weekly_report(make_body())

        self.assertFalse(result["success"])
        self.assertIn("AI 周报未通过质量检查", result["error"])


if __name__ == "__main__":
    unittest.main()
