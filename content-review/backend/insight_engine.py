#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
复盘神器 v2 · AI 洞察引擎

从 v1 insight.py 移植核心逻辑，适配 v2 数据库和 FastAPI 架构。
"""

import json
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean

import settings
from ai_goals import extract_json_object, find_terms, format_goal_contract, has_numeric_evidence
from material_evidence import evaluate_material_evidence

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 兼容：新模型路由层（本轮暂不替换现有调用逻辑）
try:
    from ai_router import run_ai_task
    from ai_config import get_config, reload_config
except Exception:
    run_ai_task = None
    get_config = None
    reload_config = None
_CONFIG_LOCAL = os.path.join(BASE_DIR, "accounts_config.json")
_CONFIG_PARENT = os.path.join(BASE_DIR, os.pardir, "复盘神器", "accounts_config.json")
_CONFIG_MATRIX = os.path.join(BASE_DIR, os.pardir, os.pardir, "Claude code_test", "小红书矩阵", "accounts_config.json")


def _get_config_file():
    """按优先级找配置文件"""
    for p in [_CONFIG_LOCAL, _CONFIG_PARENT, _CONFIG_MATRIX]:
        if os.path.exists(p):
            return p
    return None


def _conn():
    if not Path(settings.DB_PATH).exists():
        return None
    # Formal mode returns the workspace-scoped reader; legacy mode is unchanged.
    import database
    conn = database.get_connection()
    conn.row_factory = sqlite3.Row
    return conn


def _avg(nums):
    return mean(nums) if nums else 0


def _parse_date(value):
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _format_date(value):
    parsed = _parse_date(value) if not hasattr(value, "strftime") else value
    if not parsed:
        return ""
    return parsed.strftime("%Y-%m-%d")


def _latest_publish_date(conn, account_id=None):
    query = """
        SELECT MAX(publish_date) AS max_date
        FROM notes
        WHERE COALESCE(is_hidden, 0) = 0
          AND publish_date IS NOT NULL
          AND publish_date != ''
    """
    params = []
    if account_id:
        query += " AND account_id = ?"
        params.append(account_id)
    row = conn.execute(query, params).fetchone()
    return _parse_date(row["max_date"] if row else None)


def _latest_week_date(conn, account_id=None):
    query = """
        SELECT MAX(week_date) AS max_date
        FROM account_weekly
        WHERE week_date IS NOT NULL
          AND week_date != ''
    """
    params = []
    if account_id:
        query += " AND account_id = ?"
        params.append(account_id)
    row = conn.execute(query, params).fetchone()
    return _parse_date(row["max_date"] if row else None)


def _window_from_anchor(anchor, weeks):
    if not anchor:
        return None, None
    safe_weeks = max(int(weeks or 1), 1)
    end = anchor
    start = end - timedelta(days=safe_weeks * 7 - 1)
    return start, end


def get_note_date_scope(account_id=None, weeks=2, start_date=None, end_date=None, date_anchor=None):
    conn = _conn()
    if not conn:
        return {
            "mode": "none",
            "start_date": "",
            "end_date": "",
            "note_anchor": "",
            "missing_date_count": 0,
        }

    explicit_start = _parse_date(start_date)
    explicit_end = _parse_date(end_date)
    anchor = _parse_date(date_anchor) or _latest_publish_date(conn, account_id)

    missing_query = """
        SELECT COUNT(*) AS count
        FROM notes
        WHERE COALESCE(is_hidden, 0) = 0
          AND (publish_date IS NULL OR publish_date = '')
    """
    missing_params = []
    if account_id:
        missing_query += " AND account_id = ?"
        missing_params.append(account_id)
    missing_row = conn.execute(missing_query, missing_params).fetchone()
    conn.close()

    if explicit_start or explicit_end:
        mode = "explicit"
        start = explicit_start
        end = explicit_end
    else:
        mode = "data_anchor"
        start, end = _window_from_anchor(anchor, weeks)

    return {
        "mode": mode,
        "start_date": _format_date(start),
        "end_date": _format_date(end),
        "note_anchor": _format_date(anchor),
        "missing_date_count": missing_row["count"] if missing_row else 0,
    }


def get_weekly_date_scope(account_id=None, weeks=2, start_date=None, end_date=None, date_anchor=None):
    conn = _conn()
    if not conn:
        return {
            "mode": "none",
            "start_date": "",
            "end_date": "",
            "weekly_anchor": "",
        }

    explicit_start = _parse_date(start_date)
    explicit_end = _parse_date(end_date)
    anchor = _parse_date(date_anchor) or _latest_week_date(conn, account_id)
    conn.close()

    if explicit_start or explicit_end:
        mode = "explicit"
        start = explicit_start
        end = explicit_end
    else:
        mode = "data_anchor"
        start, end = _window_from_anchor(anchor, weeks)

    return {
        "mode": mode,
        "start_date": _format_date(start),
        "end_date": _format_date(end),
        "weekly_anchor": _format_date(anchor),
    }


def fetch_notes(account_id=None, weeks=2, start_date=None, end_date=None, date_anchor=None):
    """取最近 N 周的笔记（不含隐藏）"""
    conn = _conn()
    if not conn:
        return []
    date_scope = get_note_date_scope(account_id, weeks, start_date, end_date, date_anchor)
    query = """
        SELECT n.*, a.name as account_name
        FROM notes n
        JOIN accounts a ON n.account_id = a.id
        WHERE COALESCE(n.is_hidden, 0) = 0
          AND n.publish_date IS NOT NULL
          AND n.publish_date != ''
    """
    params = []
    if account_id:
        query += " AND n.account_id = ?"
        params.append(account_id)
    if date_scope.get("start_date"):
        query += " AND n.publish_date >= ?"
        params.append(date_scope["start_date"])
    if date_scope.get("end_date"):
        query += " AND n.publish_date <= ?"
        params.append(date_scope["end_date"])
    query += " ORDER BY n.publish_date DESC"
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def fetch_weekly_data(account_id, weeks=2, start_date=None, end_date=None, date_anchor=None):
    """取最近 N 周的周数据"""
    conn = _conn()
    if not conn:
        return []
    date_scope = get_weekly_date_scope(account_id, weeks, start_date, end_date, date_anchor)
    query = """
        SELECT * FROM account_weekly
        WHERE account_id = ?
    """
    params = [account_id]
    if date_scope.get("start_date"):
        query += " AND week_date >= ?"
        params.append(date_scope["start_date"])
    if date_scope.get("end_date"):
        query += " AND week_date <= ?"
        params.append(date_scope["end_date"])
    query += " ORDER BY week_date DESC"
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _truncate(text, max_len=150):
    """截断文本，避免 prompt 过长"""
    if not text:
        return ""
    text = text.strip().replace('\n', ' ')
    return text if len(text) <= max_len else text[:max_len] + "…"


def build_insight_prompt(notes, weekly_data, account_name=""):
    """构建 AI 经营诊断 Prompt，只返回固定 JSON 结构"""
    recent_week = weekly_data[0] if weekly_data else {}

    # 基本统计
    avg_views = round(_avg([n.get("views", 0) for n in notes])) if notes else 0
    avg_likes = round(_avg([n.get("likes", 0) for n in notes])) if notes else 0
    avg_saves = round(_avg([n.get("saves", 0) for n in notes])) if notes else 0
    total_comments = sum(n.get("comments", 0) for n in notes)

    # 最近笔记标题列表（最多5篇，用于经营层分析）
    recent_titles = []
    for n in sorted(
        [n for n in notes if (n.get("views") or 0) > 0],
        key=lambda x: x.get("views", 0),
        reverse=True
    )[:5]:
        recent_titles.append(f"《{n['title']}》阅读{n.get('views',0)} 赞{n.get('likes',0)} 藏{n.get('saves',0)}")

    data = {
        "账号": account_name,
        "本周核心数据": {
            "发稿数": len(notes),
            "平均阅读": avg_views,
            "平均点赞": avg_likes,
            "平均收藏": avg_saves,
            "总评论": total_comments,
            "粉丝总数": recent_week.get("followers", 0),
            "净涨粉": recent_week.get("new_followers", 0),
            "封面点击率%": recent_week.get("cover_click_rate", 0),
        },
        "近期表现笔记": recent_titles,
    }

    prompt = f"""你是一个资深小红书账号经营顾问。你只负责账号经营层面的策略判断，绝不涉及单篇笔记的具体改稿。

【内置 goal】
{format_goal_contract("dashboard_account_health")}

【输入数据】
{json.dumps(data, ensure_ascii=False, indent=2)}

【极其重要】你必须只返回纯 JSON，不要任何自然语言解释、不要 Markdown、不要代码块、不要 ```。

返回格式必须严格如下（字段名不可变）：

{{"judgment": "一句话经营判断，不超过35字", "problem": "本周最大问题，不超过40字", "reason": "原因判断，不超过80字", "next_action": "下周优先动作，不超过80字"}}

内容规则：
1. judgment：账号本周整体状态的一句话判断，35字以内
2. problem：本周经营层面的最大问题，40字以内
3. reason：为什么会出现这个问题，从经营角度分析原因，80字以内
4. next_action：下周账号层面应该优先做什么，经营层策略，80字以内
5. 所有内容必须是账号经营层判断，不能出现具体改稿表达
6. 绝对禁止出现以下词汇和表达：标题改成、标题改为、正文开头、正文改写、结尾加、CTA、逐篇、这篇笔记、单篇、具体改法、重写、修改、补写
7. 不要 Markdown、不要 #、不要 **、不要列表、不要序号
8. reason 或 problem 至少一个字段必须包含真实数字依据
9. 只输出 JSON，不要其他任何文字"""
    return prompt


_INSIGHT_BANNED_TERMS = (
    "标题改成",
    "标题改为",
    "正文开头",
    "正文改写",
    "结尾加",
    "CTA",
    "逐篇",
    "这篇笔记",
    "单篇",
    "具体改法",
    "重写",
    "修改",
    "补写",
)


def _validate_insight_json(parsed):
    required = ("judgment", "problem", "reason", "next_action")
    errors = []
    for key in required:
        if not str(parsed.get(key, "")).strip():
            errors.append(f"{key} 为空")

    joined = json.dumps(parsed, ensure_ascii=False)
    banned_hits = find_terms(joined, _INSIGHT_BANNED_TERMS)
    if banned_hits:
        errors.append("包含单篇改稿表达：" + "、".join(banned_hits))

    if not (has_numeric_evidence(parsed.get("reason", "")) or has_numeric_evidence(parsed.get("problem", ""))):
        errors.append("缺少数字依据")

    return errors


def call_ai(prompt):
    """调用 AI 生成洞察，优先走 ai_router，失败返回结构化错误"""
    if run_ai_task is not None:
        result = run_ai_task(
            "dashboard_insight",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.7,
        )
        return {
            "ok": result.get("ok", False),
            "text": result.get("content", ""),
            "provider": result.get("provider", ""),
            "model": result.get("model", ""),
            "fallback_used": result.get("fallback_used", False),
            "error": result.get("error", ""),
        }

    return {"ok": False, "error": "AI 服务不可用", "provider": "", "model": "", "fallback_used": True}


def _local_insight_fallback(notes, weekly_data, account_name):
    """AI 服务不可用时的本地兜底诊断，返回新 JSON 结构"""
    note_count = len(notes)
    known_views = [n["views"] for n in notes if n.get("views") is not None]
    avg_views = round(sum(known_views) / len(known_views)) if known_views else "暂无数据"
    if note_count == 0:
        judgment = "暂无近期笔记数据，建议先导入数据再进行诊断"
        problem = "数据不足，无法判断经营状况"
        reason = "最近两周没有检测到发布记录或导入数据"
        next_action = "导入近期笔记数据，或检查数据导入是否正常"
    else:
        materials = [evaluate_material_evidence(note) for note in notes]
        body_count = sum(1 for item in materials if item["hasEffectiveBody"])
        cover_count = sum(1 for item in materials if item["hasReliableCover"])
        judgment = f"当前周期共 {note_count} 篇，平均阅读 {avg_views}"
        problem = "当前只能确认账号指标和标题表现，内容原因仍待验证"
        reason = f"可靠正文覆盖 {body_count} 篇，可靠封面覆盖 {cover_count} 篇，材料不足的维度不生成确定原因"
        next_action = "先把标题和数据形成候选假设，再补充正文与可靠封面逐项验证"

    return {
        "judgment": judgment,
        "problem": problem,
        "reason": reason,
        "next_action": next_action,
    }


def _gate_insight_by_material(diagnosis, notes, weekly_data):
    """Keep operating diagnosis within title, metric and verified material evidence."""
    unsafe_terms = (
        "正文承接", "正文结构", "CTA", "cta", "内容承接", "封面设计导致",
        "封面导致", "主体不突出", "视觉风格", "用户被", "看完即走",
    )
    rendered = " ".join(str(value or "") for value in (diagnosis or {}).values())
    if any(term in rendered for term in unsafe_terms):
        return _local_insight_fallback(notes, weekly_data, ""), True
    result = dict(diagnosis or {})
    reason = str(result.get("reason") or "").strip()
    if reason and "待验证" not in reason:
        result["reason"] = f"待验证假设：{reason}"
    return result, False


def generate_actions(notes, weekly_data, date_scope=None):
    """基于数据生成改进策略（规则驱动，不耗 token）"""
    actions = []

    # 策略 1：更新频率
    scope_end = _parse_date((date_scope or {}).get("end_date")) or _parse_date((date_scope or {}).get("note_anchor"))
    if scope_end:
        scope_start = scope_end - timedelta(days=6)
        recent_count = len([
            n for n in notes
            if _parse_date(n.get("publish_date")) and scope_start <= _parse_date(n.get("publish_date")) <= scope_end
        ])
    else:
        recent_count = len(notes)
    if recent_count < 3:
        actions.append({
            "title": "增加更新频率",
            "desc": f"本周仅发布 {recent_count} 篇，建议保持每周至少 3-4 篇的更新节奏，维持账号活跃度。"
        })
    else:
        actions.append({
            "title": "保持更新节奏",
            "desc": f"本周发布 {recent_count} 篇，更新频率良好，继续保持。"
        })

    # 策略 2：入口指标
    if weekly_data:
        ccr = weekly_data[0].get("cover_click_rate", 0)
        if isinstance(ccr, (int, float)):
            if ccr < 1:  # 可能是小数形式
                ccr = ccr * 100
            actions.append({
                "title": "核对入口材料",
                "desc": f"本期封面点击率记录为 {ccr:.1f}%。具体原因待验证，补充可靠封面后再检查视觉与标题候选方向。"
            })

    # 策略 3：内容方向
    valid = [n for n in notes if (n.get("views") or 0) > 0]
    if valid:
        top = sorted(valid, key=lambda x: x.get("views", 0), reverse=True)[0]
        if top.get("saves", 0) > top.get("likes", 0):
            actions.append({
                "title": "验证高收藏方向",
                "desc": f"《{top.get('title', '无标题')}》收藏数高于点赞数。可将标题方向列为待验证候选，补充正文后再核对内容主题和结构。"
            })
        else:
            actions.append({
                "title": "验证标题方向",
                "desc": f"《{top.get('title', '无标题')}》为当前阅读领先内容。该排序只形成待验证方向，补充正文后再判断内容差异。"
            })

    # 补齐到 3 条
    defaults = [
        {"title": "补齐内容材料", "desc": "优先补充可靠正文和封面角色证据，再验证标题、正文和视觉候选方向。"},
        {"title": "记录候选假设", "desc": "根据标题和指标记录待验证方向，后续通过新内容数据检验。"},
        {"title": "复盘低阅读笔记", "desc": "对比候选问题内容与 TOP 内容的指标和标题文本，正文与视觉原因保留为待验证。"},
    ]
    default_index = 0
    while len(actions) < 3:
        actions.append(defaults[default_index])
        default_index += 1

    return actions[:3]


def generate_insight(account_id, weeks=2, start_date=None, end_date=None, date_anchor=None, date_mode=None):
    """
    生成 AI 经营诊断。
    返回: {"ok": True, "diagnosis": {...}, "ai_meta": {...}} 或 {"ok": False, "error": "..."}
    diagnosis 结构: {"judgment", "problem", "reason", "next_action"}
    """
    conn = _conn()
    if not conn:
        return {"ok": False, "error": "数据库不存在"}

    row = conn.execute("SELECT name FROM accounts WHERE id = ?", (account_id,)).fetchone()
    conn.close()
    account_name = row["name"] if row else ""

    note_scope = get_note_date_scope(account_id, weeks, start_date, end_date, date_anchor)
    weekly_scope = get_weekly_date_scope(account_id, weeks, start_date, end_date, date_anchor)
    notes = fetch_notes(account_id, weeks, start_date, end_date, date_anchor)
    weekly_data = fetch_weekly_data(account_id, weeks, start_date, end_date, date_anchor)

    if not notes and not weekly_data:
        return {"ok": False, "error": "最近 {} 周没有数据".format(weeks)}

    prompt = build_insight_prompt(notes, weekly_data, account_name)
    ai_result = call_ai(prompt)

    diagnosis = None
    fallback_used = False
    gate_degraded = False

    if ai_result.get("ok") and ai_result.get("text"):
        try:
            parsed = extract_json_object(ai_result["text"])
            validation_errors = _validate_insight_json(parsed)
            if not validation_errors:
                diagnosis = {
                    "judgment": str(parsed.get("judgment", ""))[:35],
                    "problem": str(parsed.get("problem", ""))[:40],
                    "reason": str(parsed.get("reason", ""))[:80],
                    "next_action": str(parsed.get("next_action", ""))[:80],
                }
                diagnosis, gate_degraded = _gate_insight_by_material(
                    diagnosis, notes, weekly_data
                )
        except (json.JSONDecodeError, ValueError):
            pass

    if diagnosis is None or gate_degraded:
        # AI 失败、JSON 解析失败或门控降级，统一走本地兜底
        diagnosis = _local_insight_fallback(notes, weekly_data, account_name)
        fallback_used = True

    return {
        "ok": True,
        "diagnosis": diagnosis,
        "ai_meta": {
            "provider": ai_result.get("provider", ""),
            "model": ai_result.get("model", ""),
            "fallback_used": fallback_used,
            "error": ai_result.get("error", "") if fallback_used else "",
        },
        "date_scope": {
            "mode": date_mode or note_scope.get("mode", ""),
            "start_date": note_scope.get("start_date", ""),
            "end_date": note_scope.get("end_date", ""),
            "note_anchor": note_scope.get("note_anchor", ""),
            "weekly_anchor": weekly_scope.get("weekly_anchor", ""),
            "weekly_start_date": weekly_scope.get("start_date", ""),
            "weekly_end_date": weekly_scope.get("end_date", ""),
            "missing_date_count": note_scope.get("missing_date_count", 0),
            "note_count": len(notes),
            "weekly_count": len(weekly_data),
        },
    }
