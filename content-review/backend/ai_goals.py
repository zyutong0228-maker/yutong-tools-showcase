#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 内置目标与输出质量检查。

这些规则只服务后端 AI 内核，不外显到前端入口。
"""

import json
import re
from typing import Iterable, List


GOAL_CONTRACTS = {
    "dashboard_account_health": {
        "goal": "判断当前账号经营状态，找出本周最值得优先处理的经营问题。",
        "input_boundary": [
            "账号名",
            "本周核心数据",
            "近期表现笔记标题和基础数据",
        ],
        "must_answer": [
            "整体经营判断",
            "最大经营问题",
            "问题原因",
            "下周优先动作",
        ],
        "constraints": [
            "只做账号层判断，禁止展开单篇改稿。",
            "每个判断必须能回到输入数据。",
            "只保留一个主要问题和一个优先动作。",
        ],
    },
    "note_deep_diagnosis": {
        "goal": "基于现有依据做边界清晰的单篇笔记诊断，而非强行完整诊断。",
        "input_boundary": [
            "当前笔记数据",
            "账号近期均值",
            "标题",
            "P28E materialEvidence",
            "effectiveBodyText",
            "可靠封面信息",
            "可靠正文图片 OCR",
            "诊断模式",
            "allowedCapabilities",
            "blockedCapabilities",
            "missingMaterials",
        ],
        "must_answer": [
            "诊断模式或置信度",
            "有输入依据的事实",
            "受能力许可的有限推测",
            "需要补材料或实验的待验证方向",
            "材料与样本限制",
        ],
        "constraints": [
            "不得评价缺失材料。",
            "缺少正文时不得生成正文结构、CTA、节奏或正文原因。",
            "缺少可靠封面时不得生成封面视觉结论。",
            "正文图片 OCR 未完成时不得猜测图片文字或内容。",
            "缺少曝光或阅读时，禁止判断点击转化。",
            "缺少互动数据时，禁止判断内容共鸣。",
            "不得把推测写成确定事实。",
            "TOP 只表示正式排序，不得改写成爆款。",
            "缺失指标保持缺失，不得写成 0。",
            "确定性因果默认关闭。",
            "数据不足时输出参考分析，不得装作完整复盘。",
            "所有建议必须绑定已有依据或明确需要补充的材料。",
            "建议必须具体到可执行动作。",
        ],
    },
    "weekly_single_local_optimize": {
        "goal": "在本地单账号周报底稿基础上，补强判断依据、优先级和下周动作。",
        "input_boundary": [
            "本地单账号周报底稿",
            "当前账号和稳定 ID",
            "报告周期",
            "逐篇 P28E materialEvidence",
            "逐篇 allowedCapabilities",
        ],
        "must_answer": [
            "周期结论",
            "关键数据",
            "有证据支持的内容观察",
            "材料或样本限制",
            "待验证动作",
        ],
        "constraints": [
            "保留本地周报骨架。",
            "禁止新增底稿没有支撑的 KPI。",
            "一篇笔记的材料能力不得扩大到其他笔记。",
            "TOP 只表示排序，不得改写成爆款。",
            "缺失指标保持缺失，不得写成 0。",
            "确定性因果默认关闭。",
            "下周动作最多三项。",
        ],
    },
    "weekly_single_data_review": {
        "goal": "基于单账号数据直接生成运营周报，重点给出数据判断和可执行动作。",
        "input_boundary": [
            "单账号数据摘要",
            "当前账号和稳定 ID",
            "报告周期",
            "逐篇 P28E materialEvidence",
            "逐篇 allowedCapabilities",
        ],
        "must_answer": [
            "周期结论",
            "关键数据",
            "有证据支持的内容观察",
            "材料或样本限制",
            "待验证动作",
        ],
        "constraints": [
            "以数据为判断起点。",
            "无法由数据支撑的内容必须说明数据不足。",
            "只能使用对应笔记已开放的材料能力。",
            "TOP 只表示排序，不得改写成爆款。",
            "缺失指标保持缺失，不得写成 0。",
            "确定性因果默认关闭。",
            "下周动作最多三项。",
        ],
    },
    "weekly_matrix_local_optimize": {
        "goal": "在本地矩阵周报底稿基础上，核对逐账号事实并形成有限推测和待验证动作。",
        "input_boundary": [
            "本地矩阵周报底稿",
            "纳入账号和稳定 ID",
            "报告周期",
            "逐篇 P28E materialEvidence",
            "逐篇 allowedCapabilities",
        ],
        "must_answer": [
            "有证据支持的逐账号事实",
            "受样本和材料约束的有限推测",
            "材料或样本限制",
            "逐账号待验证动作",
        ],
        "constraints": [
            "每个账号判断必须绑定真实账号名。",
            "风险账号必须引用真实数据。",
            "资源分配建议必须对应账号表现。",
            "账号之间不得共享笔记材料能力。",
            "TOP 只表示排序，不得改写成爆款。",
            "缺失指标保持缺失，不得写成 0。",
            "确定性因果默认关闭。",
        ],
    },
    "weekly_matrix_data_review": {
        "goal": "基于矩阵数据核对逐账号事实，并形成受证据约束的推测和待验证动作。",
        "input_boundary": [
            "矩阵数据摘要",
            "纳入账号和稳定 ID",
            "报告周期",
            "逐篇 P28E materialEvidence",
            "逐篇 allowedCapabilities",
        ],
        "must_answer": [
            "有证据支持的逐账号事实",
            "受样本和材料约束的有限推测",
            "材料或样本限制",
            "逐账号待验证动作",
        ],
        "constraints": [
            "所有账号名必须来自输入数据。",
            "禁止使用占位账号名。",
            "资源分配建议必须能回到账号表现差异。",
            "账号之间不得共享笔记材料能力。",
            "TOP 只表示排序，不得改写成爆款。",
            "缺失指标保持缺失，不得写成 0。",
            "确定性因果默认关闭。",
        ],
    },
}


PLACEHOLDER_TERMS = ("账号A", "账号B", "账号C", "某账号", "某篇", "某内容")


def format_goal_contract(goal_id: str) -> str:
    """把内置目标序列化为 prompt 可读文本。"""
    contract = GOAL_CONTRACTS.get(goal_id)
    if not contract:
        return ""
    return json.dumps(contract, ensure_ascii=False, indent=2)


def strip_code_fence(content: str) -> str:
    """清理常见代码块包装。"""
    text = (content or "").strip()
    if not text.startswith("```"):
        return text
    text = text.strip("`").strip()
    first_newline = text.find("\n")
    if first_newline > 0:
        lang = text[:first_newline].strip().lower()
        if lang in ("json", "markdown", "md"):
            return text[first_newline + 1 :].strip()
    return text


def extract_json_object(content: str) -> dict:
    """从 AI 文本中提取顶层 JSON 对象。"""
    text = strip_code_fence(content)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("未找到 JSON 对象")
    return json.loads(text[start : end + 1])


def find_terms(text: str, terms: Iterable[str]) -> List[str]:
    """返回文本中命中的禁用词。"""
    raw = str(text or "")
    return [term for term in terms if term and term in raw]


def missing_markdown_sections(markdown: str, required_keywords: Iterable[str]) -> List[str]:
    """按关键词检查 Markdown 模块是否完整。"""
    raw = str(markdown or "")
    return [keyword for keyword in required_keywords if keyword not in raw]


def has_numeric_evidence(text: str) -> bool:
    """判断文本里是否至少包含一个数字证据。"""
    return bool(re.search(r"\d", str(text or "")))
