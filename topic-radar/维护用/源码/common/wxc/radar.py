"""关键词选题雷达：全局脚本安装与探活、关键词搜视频、搜博主、多博主下载衔接。

规则：
- 搜索方式 19 是微信内部用法，必须先探活再搜索；不可用或被删脚本时绝不返回空表，必须报明原因并给出备用方案。
- 每次关键词搜索每页间隔固定不少于 3 秒，--pages 按每个关键词计算，全部关键词合计最多 20 页。
- 雷达结果.json 和 素材清单.json 只保存公开信息与基础标识，绝不落盘签名下载地址、urlToken、decodeKey、spec 或整条原始返回。
"""

import html
import inspect
import json
import re
import time
import urllib.parse
from pathlib import Path

from . import download, excel, feeds, media, service
from .api import TASK_ACTIVE, TASK_PAUSED, Api, ApiUnavailable, task_status_code, task_status_text
from .manifest import (RADAR_RESULT_NAME, REACTION_VERSION, REACTION_VERSION_FIELD,
                       Manifest, current_counts, editing)
from .util import (PageDisconnected, StructuredUserError, UserError, atomic_write_json, atomic_write_text,
                   human_size, in_range, now, parse_date, range_label, safe_name, sanitize_contacts, say, scrub, today)

SCRIPT_MARKER = service.SCRIPT_MARKER
SCRIPT_PREFIX = "wxcScene:"
SCENE_VIDEOS = 19
DEFAULT_PAGES_PER_KEYWORD = 6
MAX_TOTAL_PAGES = 20
MIN_PAUSE_SECONDS = 3.0

# 挑中视频取最新可下载对象的尝试顺序：真机实测若发现某条路不可用，只改这一行顺序即可
FETCH_ENTRY_ORDER = ("feed_profile", "account_feeds")

SENSITIVE_KEYS = {
    "url", "urlToken", "URLToken", "decodeKey", "decode_key",
    "spec", "fullUrl", "encfilekey", "token", "sign",
    "_coverUrl", "coverUrl", "thumbUrl", "headUrl", "authIconUrl", "authIcon",
    "_memory_entries",
}
_SENSITIVE_LOWER = {k.lower() for k in SENSITIVE_KEYS} | {
    "url_token", "api_key", "apikey", "x-api-key", "authorization",
    "password", "passwd", "secret", "access_token", "refresh_token",
    "deepseek_key", "deepseek-key",
}


def sanitize_radar_value(value):
    """递归移除临时下载地址、签名口令与 API 密钥等敏感键。"""
    if isinstance(value, dict):
        cleaned = {}
        for k, v in value.items():
            key_str = str(k)
            if key_str in SENSITIVE_KEYS or key_str.lower() in _SENSITIVE_LOWER:
                continue
            cleaned[k] = sanitize_radar_value(v)
        return cleaned
    if isinstance(value, list):
        return [sanitize_radar_value(item) for item in value]
    return value

def sanitize_work_metadata(work):
    cleaned = sanitize_radar_value(work)
    for key in ("博主", "封面标题", "视频描述"):
        if isinstance(cleaned.get(key), str):
            cleaned[key] = sanitize_contacts(cleaned[key])
    if isinstance(cleaned.get("话题"), list):
        cleaned["话题"] = [sanitize_contacts(tag) for tag in cleaned["话题"]]
    return cleaned


_EM_TAG = re.compile(r"</?em\b[^>]*>", re.IGNORECASE)


def clean_highlight(text):
    """去掉搜索高亮的 <em> 标签，还原常见 HTML 转义符，保留 #话题。"""
    raw = str(text or "")
    cleaned = _EM_TAG.sub("", raw)
    return html.unescape(cleaned).strip()


def _dedupe_list(items):
    seen = set()
    result = []
    for item in items or []:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


# ---------------- 全局脚本安装与探活 ----------------

def install_script():
    bundled = service.bundled_global_script()
    if not bundled.is_file():
        raise UserError(f"找不到内置的全局脚本模板：{bundled}")
    bundled_text = bundled.read_text(encoding="utf-8")
    service.ensure_runtime()
    target = service.global_script_target()
    updating = target.is_file()
    if updating:
        existing = target.read_text(encoding="utf-8", errors="replace")
        if SCRIPT_MARKER not in existing:
            raise UserError(
                f"{target} 已经存在，而且不是本工具安装的脚本。"
                "为了不覆盖你自己的脚本，没有改动它。请先手动备份或移走后再试"
            )
        if existing == bundled_text:
            return {
                "安装": False,
                "更新": False,
                "路径": str(target),
                "需要重启微信": False,
                "说明": "关键词搜索脚本已经是最新版，无需重复安装",
            }
    atomic_write_text(target, bundled_text)
    action = "更新" if updating else "安装"
    return {
        "安装": True,
        "更新": updating,
        "路径": str(target),
        "需要重启微信": True,
        "说明": (
            f"关键词搜索脚本已{action}。请保持下载器运行，完全退出微信再重开。"
            "按 Command+Q 或点菜单「微信 → 退出微信」，Dock 上微信图标下面的小圆点消失才算退出。"
            "重开微信后打开视频号页面，再运行 env check"
        ),
    }


def _fallback_advice(keywords=None):
    kw_list = _dedupe_list(keywords)
    sample_kw = kw_list[0] if kw_list else "关键词"
    return {
        "说明": "可以改用备用方案：先按关键词找相关博主，挑好博主后再批量拉取近 N 天作品并合并出表",
        "第1步_找博主命令": f'wxc.py search accounts --keyword "{sample_kw}"',
        "第2步_拉作品出表命令": 'wxc.py search by-accounts --username "<确认后的username>" --days 30 --folder "<输出文件夹>"',
    }


def _action_hint(status_code):
    hints = {
        "script_missing": "先运行 `wxc.py env install-script` 安装脚本，启动下载器后刷新视频号页面，再探测",
        "script_conflict": "先检查 ~/.wx-channels/global.js 是否自己放的脚本，确认可替换后移走再安装",
        "downloader_stopped": "先征得用户同意，再运行 `wxc.py env start --agree` 启动下载器",
        "channels_disconnected": "请打开或刷新电脑微信里的视频号页面并保持开着，探测仍不通时再完全退出微信重开",
        "wechat_restart_required": "脚本已装好但微信还没加载，请完全退出电脑微信（彻底关闭，不只关小窗口）再重开，打开视频号页面后再试",
        "scene19_unavailable": "微信内部搜索入口不可用，建议改用备用方案（先搜博主再批量拉作品）",
    }
    return hints.get(status_code, "请运行 `wxc.py env check` 查看详情")


def probe(api=None):
    api = api or Api(timeout=15)
    script_info = service.inspect_global_script()
    alive = api.alive()
    connected = api.channels_connected() if alive else False
    res = service._probe_keyword_search(api, script_info, alive, connected)
    return {
        **res,
        "脚本": script_info,
        "下载器在运行": alive,
        "视频号页面已连上": connected,
        "建议操作": "" if res["可用"] else _action_hint(res["状态码"]),
    }


# ---------------- 搜索结果清洗 ----------------

def _extract_export_id(entry):
    extend = entry.get("objectExtend") or {}
    return str(extend.get("exportId") or entry.get("exportId") or "").strip()


def _extract_nonce_id(entry):
    extend = entry.get("objectExtend") or {}
    return str(entry.get("objectNonceId") or extend.get("objectNonceId") or "").strip()


def _is_video_entry(entry):
    if not isinstance(entry, dict) or not entry.get("id") or not int(entry.get("createtime") or 0):
        return False
    desc = entry.get("objectDesc") or {}
    item = feeds.media(entry)
    duration = int(item.get("videoPlayLen") or 0)
    if entry.get("liveInfo") and duration <= 0:
        return False
    media_type = desc.get("mediaType")
    if media_type is not None and int(media_type or 0) not in (0, 4) and duration <= 0:
        return False
    return True


def _normalize_search_work(entry, keyword, captured, *, include_cover=False):
    if not _is_video_entry(entry):
        return None
    desc = entry.get("objectDesc") or {}
    raw_desc = desc.get("description") or ""
    description = clean_highlight(raw_desc)
    title = clean_highlight(feeds.short_title(entry))
    title_source = "平台短标题"
    if not title:
        title = feeds.first_sentence(description)
        title_source = "描述第一句"
    item = feeds.media(entry)
    contact = entry.get("contact") or {}
    published = feeds.from_timestamp(entry.get("createtime"))
    export_id = _extract_export_id(entry)
    work_link = (
        "https://channels.weixin.qq.com/finder-preview/pages/feed?eid=" + urllib.parse.quote(export_id)
        if export_id else ""
    )
    counts = feeds.counts(entry)
    counts["抓取时间"] = captured
    counts[REACTION_VERSION_FIELD] = REACTION_VERSION
    work = {
        "作品ID": str(entry["id"]),
        "发布时间": published.isoformat(),
        "发布日期": published.date().isoformat(),
        "博主": clean_highlight(contact.get("nickname") or "") or "未知博主",
        "博主username": str(contact.get("username") or "").strip(),
        "封面标题": title,
        "封面标题来源": title_source,
        "视频描述": description,
        "时长秒": int(item.get("videoPlayLen") or 0),
        "数据": counts,
        "命中关键词": [keyword] if keyword else [],
        "作品链接": work_link,
        "exportId": export_id,
        "objectNonceId": _extract_nonce_id(entry),
        "类型": "视频",
    }
    if include_cover:
        work["_coverUrl"] = str(item.get("coverUrl") or item.get("thumbUrl") or "")
    return work


def _merge_work(existing, incoming):
    for kw in incoming.get("命中关键词") or []:
        if kw not in existing["命中关键词"]:
            existing["命中关键词"].append(kw)
    for key in ("博主", "博主username", "封面标题", "视频描述", "作品链接", "exportId", "objectNonceId", "_coverUrl"):
        if not existing.get(key) and incoming.get(key):
            existing[key] = incoming[key]
    if incoming.get("时长秒") and not existing.get("时长秒"):
        existing["时长秒"] = incoming["时长秒"]
    old_counts = existing.get("数据") or {}
    new_counts = incoming.get("数据") or {}
    for metric in ("点赞", "评论", "转发", "红心"):
        if old_counts.get(metric) is None and new_counts.get(metric) is not None:
            old_counts[metric] = new_counts[metric]
    if new_counts.get("抓取时间"):
        old_counts["抓取时间"] = new_counts["抓取时间"]
    existing["数据"] = old_counts


def _merge_web_work(existing, incoming, kw_list):
    """网页模式多关键词去重时保留可展示的短标题、描述，按搜索词顺序合并命中词与话题。"""
    if incoming.get("封面标题来源") == "平台短标题" and incoming.get("封面标题"):
        if existing.get("封面标题来源") != "平台短标题" or not existing.get("封面标题"):
            existing["封面标题"] = incoming["封面标题"]
            existing["封面标题来源"] = incoming["封面标题来源"]
        else:
            old_title = existing["封面标题"]
            new_title = incoming["封面标题"]
            if new_title != old_title and old_title not in new_title and new_title not in old_title:
                existing["封面标题"] = f"{old_title} / {new_title}"
            elif old_title in new_title:
                existing["封面标题"] = new_title
    old_desc = existing.get("视频描述") or ""
    new_desc = incoming.get("视频描述") or ""
    if new_desc and new_desc != old_desc:
        if not old_desc or old_desc in new_desc:
            existing["视频描述"] = new_desc
        elif new_desc not in old_desc:
            existing["视频描述"] = f"{old_desc} / {new_desc}"
    _merge_work(existing, incoming)
    merged_set = set(existing.get("命中关键词") or [])
    existing["命中关键词"] = [k for k in kw_list if k in merged_set]
    existing["话题"] = _dedupe_list((existing.get("话题") or []) + (incoming.get("话题") or []))


def default_excel_name(keywords, day=None):
    day = day or today()
    kw_list = _dedupe_list(keywords)
    if not kw_list:
        label = "选题"
    elif len(kw_list) == 1:
        label = safe_name(kw_list[0], max_len=24)
    else:
        label = f"{safe_name(kw_list[0], max_len=16)}等{len(kw_list)}词"
    return f"选题雷达-{label}-{day.strftime('%Y%m%d')}.xlsx"


def _resolve_excel_filename(keywords, prev_data=None):
    if prev_data and prev_data.get("Excel文件名"):
        if prev_data.get("搜索关键词") == keywords:
            return prev_data["Excel文件名"]
    return default_excel_name(keywords)


def _preview_radar_rows(works_map, ids):
    rows = []
    for index, wid in enumerate(ids, 1):
        work = works_map[wid]
        data = work.get("数据") or {}
        rows.append({
            "排名": index,
            "发布日期": work.get("发布日期"),
            "博主": work.get("博主"),
            "封面标题": work.get("封面标题"),
            "转发量": data.get("转发"),
            "红心数": data.get("红心"),
            "点赞数": data.get("点赞"),
            "评论数": data.get("评论"),
            "搜到它的关键词": "、".join(work.get("命中关键词") or []),
            "作品ID": wid,
        })
    return rows


def _check_radar_folder(folder):
    folder_path = Path(folder).expanduser().resolve()
    if Manifest.exists(folder_path):
        manifest = Manifest.load(folder_path)
        account = manifest.data.get("账号") or {}
        if not manifest.is_radar and account.get("username"):
            raise UserError(
                f"这个文件夹已经属于单个博主（{account.get('昵称') or ''} {account.get('username')}），"
                "不能放选题雷达结果。请换一个专题文件夹"
            )
    return folder_path


# ---------------- 关键词搜视频 ----------------

def _inspect_video_search_page(raw, kw_list):
    """检查关键词搜视频接口回包是否正常。缺列表或报错绝不当成正常空结果。"""
    if not isinstance(raw, dict) or raw.get("wxc_shim") != 1:
        raise StructuredUserError(
            "关键词搜索脚本没有生效，请完全退出电脑微信再重开一次，打开视频号页面后再试",
            {
                "可用": False,
                "状态码": "wechat_restart_required",
                "建议操作": _action_hint("wechat_restart_required"),
                "备用方案": _fallback_advice(kw_list),
            },
        )
    if raw.get("errCode") not in (0, None):
        return False, None, scrub(raw.get("errMsg") or f"错误码 {raw.get('errCode')}")
    if "data" in raw and not isinstance(raw.get("data"), dict):
        return False, None, "微信返回的搜索结果结构异常（data 格式不对），搜索方式 19 可能已变动"
    inner = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    if inner.get("errCode") not in (0, None):
        return False, None, scrub(inner.get("errMsg") or f"错误码 {inner.get('errCode')}")
    if "objectList" not in inner or not isinstance(inner.get("objectList"), list):
        return False, None, "微信搜索响应里缺少视频列表（objectList），搜索方式 19 可能已变动或失效"
    objects = inner["objectList"]
    if objects and not any(isinstance(entry, dict) and entry.get("id") for entry in objects):
        return False, None, "微信返回的视频列表缺少作品标识（id），接口结构可能已变动"
    return True, inner, ""


def _video_search_error(reason, keywords):
    return StructuredUserError(
        f"关键词搜视频暂时不可用（{reason}）",
        {
            "可用": False,
            "状态码": "scene19_unavailable",
            "原因": reason,
            "建议操作": _action_hint("scene19_unavailable"),
            "备用方案": _fallback_advice(keywords),
        },
    )


def matched_keywords_for_work(work, keywords, *, short_title=None, tags=None):
    """按视频描述、平台短标题、话题文字计算命中关键词列表（不含封面 OCR 文字）。"""
    if short_title is None:
        title_text = (
            work.get("封面标题") or ""
            if work.get("封面标题来源") == "平台短标题"
            else ""
        )
    else:
        title_text = short_title or ""
    tag_list = tags if tags is not None else (work.get("话题") or [])
    fields = [work.get("视频描述") or "", title_text]
    for tag in tag_list:
        raw_tag = str(tag or "")
        if raw_tag:
            fields.append(raw_tag)
            stripped = raw_tag.lstrip("#＃")
            if stripped and stripped != raw_tag:
                fields.append(stripped)
    lowered_fields = [f.casefold() for f in fields if f]
    matched = []
    for kw in keywords or ():
        needle = str(kw or "").strip().casefold()
        if needle and any(needle in field for field in lowered_fields):
            matched.append(kw)
    return matched


def sort_web_radar_ids(works_map, ids, sort_by="forward"):
    """网页列表排序：先按命中关键词数从多到少，再按所选指标从高到低。"""
    ordered = excel.sort_radar_ids(works_map, ids, sort_by)
    return sorted(
        ordered,
        key=lambda wid: len(works_map[wid].get("命中关键词") or []),
        reverse=True,
    )


def search_videos(keywords, start, end, folder, pages=DEFAULT_PAGES_PER_KEYWORD, sort_by="forward",
                  top=0, no_excel=False, api=None, *, max_results=None, checkpoint=None,
                  finish_checkpoint=None, on_progress=None, include_cover=False, include_work=None):
    """网页模式共用翻页逻辑：先保底每个关键词搜第 1 页，再轮转补齐到 N 条，按命中数和指标排序。"""
    web = max_results is not None
    kw_list = _dedupe_list(keywords)
    if not kw_list:
        raise UserError("请至少提供一个搜索关键词")
    if web:
        if type(max_results) is not int or max_results < 1:
            raise UserError("最多找的条数必须是正整数")
        if len(kw_list) > MAX_TOTAL_PAGES:
            raise UserError(f"一次最多同时搜 {MAX_TOTAL_PAGES} 个关键词")
        pages = MAX_TOTAL_PAGES
    pages = int(pages)
    if pages < 1:
        raise UserError("每个关键词的翻页数至少为 1")
    total_pages_budget = len(kw_list) * pages
    if not web and total_pages_budget > MAX_TOTAL_PAGES:
        raise UserError(
            f"一次任务所有关键词合计最多翻 {MAX_TOTAL_PAGES} 页"
            f"（当前 {len(kw_list)} 个关键词 × {pages} 页 = {total_pages_budget} 页）。请减少关键词数量或把 --pages 调小"
        )
    if sort_by not in excel.RADAR_SORTS:
        raise UserError("排序只能选：forward（转发）、fav（红心）、like（点赞）、comment（评论）、date（发布日期）")
    top = int(top or 0)
    if top < 0:
        raise UserError("--top 不能小于 0")
    folder_path = None if web else _check_radar_folder(folder)

    def pause(seconds=0):
        if checkpoint is not None:
            checkpoint(seconds)
        elif seconds:
            time.sleep(seconds)

    def finish_pause(seconds=0):
        if finish_checkpoint is not None:
            finish_checkpoint(seconds)
        else:
            pause(seconds)

    def report_progress(kw_index, kw_text, page_num, pages_done_total, found_count, stage_name="page1"):
        if on_progress:
            on_progress({
                "keywordIndex": kw_index + 1,
                "keywordTotal": len(kw_list),
                "keyword": kw_text,
                "page": page_num,
                "pagesAttempted": pages_done_total,
                "maxPages": MAX_TOTAL_PAGES,
                "found": found_count,
                "candidates": found_count,
                "limit": max_results,
                "stage": stage_name,
            })

    api = api or Api()
    pause()
    probe_res = probe(api)
    if not probe_res["可用"]:
        raise StructuredUserError(
            probe_res["说明"],
            {
                "可用": False,
                "状态码": probe_res["状态码"],
                "原因": probe_res["说明"],
                "建议操作": probe_res["建议操作"],
                "备用方案": _fallback_advice(kw_list),
            },
        )

    captured = now().isoformat()
    deduped = {}
    hidden_work_ids = set()
    out_of_range_ids = set()
    kw_stats = []
    notes = []
    valid_pages_total = 0
    pages_attempted = 0
    abnormal_errors = []
    stop_reason = ""

    if web:
        states = [{
            "kw": kw, "index": idx, "marker": "", "seen_markers": set(),
            "empty_streak": 0, "pages_done": 0, "scanned": 0, "matched": 0,
            "min_day": "", "max_day": "", "finished": False, "problem": "",
        } for idx, kw in enumerate(kw_list)]
        fatal_abort = False
        page_disconnected = False

        def fetch_web_page(st, stage_name):
            nonlocal valid_pages_total, pages_attempted
            if pages_attempted > 0:
                pause(MIN_PAUSE_SECONDS)
            pause()
            page = st["pages_done"] + 1
            report_progress(st["index"], st["kw"], page, pages_attempted, len(deduped), stage_name)
            pages_attempted += 1
            try:
                raw = api.search_raw(f"{SCRIPT_PREFIX}{SCENE_VIDEOS}:{st['kw']}", next_marker=st["marker"])
            except ApiUnavailable as error:
                if not deduped:
                    raise
                st["problem"] = scrub(error)
                detail = scrub(f"关键词「{st['kw']}」第 {page} 页连接中断：{st['problem']}")
                notes.append(detail)
                abnormal_errors.append(detail)
                return "fatal"
            except (UserError, json.JSONDecodeError) as error:
                msg = scrub(error)
                if "视频号页面还没连上" in msg:
                    if not deduped:
                        raise
                    st["problem"] = msg
                    detail = scrub(f"关键词「{st['kw']}」第 {page} 页中断：{msg}")
                    notes.append(detail)
                    abnormal_errors.append(detail)
                    return "fatal"
                ok, inner, err_msg = False, None, msg
            else:
                try:
                    ok, inner, err_msg = _inspect_video_search_page(raw, kw_list)
                except StructuredUserError as error:
                    if not deduped:
                        raise
                    st["problem"] = scrub(str(error))
                    detail = scrub(f"关键词「{st['kw']}」第 {page} 页全局搜索异常：{st['problem']}")
                    notes.append(detail)
                    abnormal_errors.append(detail)
                    return "fatal"
            if not ok:
                st["problem"] = f"第 {page} 页接口报错：{err_msg}"
                detail = scrub(f"关键词「{st['kw']}」{st['problem']}")
                notes.append(detail)
                abnormal_errors.append(detail)
                return "keyword_error"

            valid_pages_total += 1
            objects = inner["objectList"]
            st["pages_done"] = page
            for entry in objects:
                work = _normalize_search_work(entry, st["kw"], captured, include_cover=include_cover)
                if not work:
                    continue
                st["scanned"] += 1
                day_str = work["发布日期"]
                if not st["min_day"] or day_str < st["min_day"]:
                    st["min_day"] = day_str
                if not st["max_day"] or day_str > st["max_day"]:
                    st["max_day"] = day_str
                work["话题"] = _web_tags(entry)
                matched_kws = matched_keywords_for_work(
                    work, kw_list,
                    short_title=clean_highlight(feeds.short_title(entry)),
                    tags=work["话题"],
                )
                if not matched_kws:
                    continue
                work["命中关键词"] = matched_kws
                if not in_range(parse_date(day_str), start, end):
                    out_of_range_ids.add(work["作品ID"])
                    continue
                wid = work["作品ID"]
                if wid in hidden_work_ids:
                    continue
                if include_work is not None and not include_work(work):
                    hidden_work_ids.add(wid)
                    deduped.pop(wid, None)
                    continue
                st["matched"] += 1
                if wid in deduped:
                    _merge_web_work(deduped[wid], work, kw_list)
                else:
                    deduped[wid] = work

            say(f"[{st['kw']}] 第 {page} 页：{len(objects)} 条原始结果，累计范围内 {len(deduped)} 条")
            report_progress(st["index"], st["kw"], page, pages_attempted, len(deduped), stage_name)

            new_marker = inner.get("lastBuff") or inner.get("lastBuffer") or ""
            cont = inner.get("objectContinueFlag") if "objectContinueFlag" in inner else inner.get("continueFlag")
            if (cont is not None and not cont) or not new_marker:
                st["finished"] = True
                return "ok"
            if pages_attempted >= MAX_TOTAL_PAGES:
                return "ok"
            if new_marker == st["marker"] or new_marker in st["seen_markers"]:
                st["problem"] = "接口给的下一页位置重复了，后面的结果可能没拿到"
                detail = scrub(f"关键词「{st['kw']}」{st['problem']}")
                notes.append(detail)
                abnormal_errors.append(detail)
                return "keyword_error"
            st["seen_markers"].add(new_marker)
            st["marker"] = new_marker
            if not objects:
                st["empty_streak"] += 1
                if st["empty_streak"] >= 3:
                    st["problem"] = "连续 3 页没有返回结果，已停止翻页"
                    detail = scrub(f"关键词「{st['kw']}」{st['problem']}")
                    notes.append(detail)
                    abnormal_errors.append(detail)
                    return "keyword_error"
            else:
                st["empty_streak"] = 0
            return "ok"

        # 阶段 1：保底每个关键词至少搜第 1 页；单词报错只记失败继续后续词，全局异常才中止。
        try:
            for st in states:
                if pages_attempted >= MAX_TOTAL_PAGES:
                    break
                outcome = fetch_web_page(st, "page1")
                if outcome == "fatal":
                    fatal_abort = True
                    stop_reason = "partial"
                    break

            # 阶段 2：若还不够 N 条，按轮转顺序继续给正常未翻完的关键词翻第 2+ 页。
            while not fatal_abort and len(deduped) < max_results and pages_attempted < MAX_TOTAL_PAGES:
                progressed = False
                for st in states:
                    if len(deduped) >= max_results or pages_attempted >= MAX_TOTAL_PAGES:
                        break
                    if st["finished"] or st["problem"]:
                        continue
                    progressed = True
                    outcome = fetch_web_page(st, "round_robin")
                    if outcome == "fatal":
                        fatal_abort = True
                        stop_reason = "partial"
                        break
                if not progressed:
                    break
        except PageDisconnected as error:
            if not deduped:
                raise
            fatal_abort = True
            page_disconnected = True
            stop_reason = "partial"
            detail = scrub(error)
            notes.append(detail)
            abnormal_errors.append(detail)

        for st in states:
            if st["problem"]:
                stat_note = scrub(st["problem"])
            elif st["pages_done"] == 0:
                stat_note = "未执行（已中止）" if fatal_abort else f"未执行（已达 {MAX_TOTAL_PAGES} 页上限）"
            elif st["finished"]:
                stat_note = "已翻完"
            elif page_disconnected:
                stat_note = "等待网页响应超时，已保留搜到的作品"
            elif len(deduped) >= max_results:
                stat_note = "达到设定条数"
            else:
                stat_note = f"达到 {MAX_TOTAL_PAGES} 页上限"
            kw_stats.append({
                "关键词": st["kw"],
                "翻页数": st["pages_done"],
                "扫描视频数": st["scanned"],
                "日期范围内": st["matched"],
                "最早发布日期": st["min_day"],
                "最晚发布日期": st["max_day"],
                "已翻完": st["finished"],
                "说明": stat_note,
            })

        if abnormal_errors and not deduped:
            raise _video_search_error(abnormal_errors[0], kw_list)

        for work in deduped.values():
            merged_hits = set(work.get("命中关键词") or [])
            work["命中关键词"] = [k for k in kw_list if k in merged_hits]

        ordered_ids = sort_web_radar_ids(deduped, list(deduped), sort_by)
        if abnormal_errors:
            stop_reason = "partial"
        elif not stop_reason:
            if len(deduped) >= max_results:
                stop_reason = "limit"
            elif all(st["finished"] for st in states):
                stop_reason = "exhausted"
            elif pages_attempted >= MAX_TOTAL_PAGES:
                stop_reason = "page_limit"
            else:
                stop_reason = "exhausted"
        ordered_ids = ordered_ids[:max_results]
        kept_works = {wid: deduped[wid] for wid in ordered_ids}

        found = len(kept_works)
        messages = {
            "limit": f"已找到 {found} 条，达到设定条数",
            "page_limit": f"翻到上限（{MAX_TOTAL_PAGES} 页），只找到 {found} 条",
            "exhausted": f"微信没有更多结果，共 {found} 条",
            "partial": f"搜索中途失败，已找到 {found} 条",
        }
        message = messages[stop_reason]
        if found == 0 and out_of_range_ids:
            date_note = f"共搜到 {len(out_of_range_ids)} 条，但发布日期都不在范围内"
            if stop_reason == "exhausted":
                message = date_note
            elif stop_reason == "page_limit":
                message = f"翻到上限（{MAX_TOTAL_PAGES} 页），{date_note}"
        finish_pause()
        result = {
            "模式": "选题雷达", "搜索关键词": kw_list, "来源": "关键词搜视频（搜索方式 19）",
            "范围": range_label(start, end), "主排序": sort_by, "抓取时间": captured,
            "作品": kept_works,
            "停止原因": stop_reason, "翻页数": pages_attempted, "各关键词统计": kw_stats,
            "网页已断开": page_disconnected,
            "提醒": message, "结果不完整": stop_reason in ("partial", "page_limit"),
            "不完整原因": notes or ([message] if stop_reason == "page_limit" else []),
        }
        if include_work is not None:
            result["屏蔽作品数"] = len(hidden_work_ids)
        return result

    for kw_index, kw in enumerate(kw_list):
        if kw_index > 0:
            pause(MIN_PAUSE_SECONDS)
        marker = ""
        seen_markers = set()
        empty_streak = 0
        pages_done = 0
        scanned = 0
        matched = 0
        min_day = ""
        max_day = ""
        finished = False
        problem = ""

        for page in range(1, pages + 1):
            if page > 1:
                pause(MIN_PAUSE_SECONDS)
            pause()
            pages_attempted += 1
            try:
                raw = api.search_raw(f"{SCRIPT_PREFIX}{SCENE_VIDEOS}:{kw}", next_marker=marker)
            except (UserError, json.JSONDecodeError) as error:
                ok, inner, err_msg = False, None, scrub(error)
            else:
                ok, inner, err_msg = _inspect_video_search_page(raw, kw_list)
            if not ok:
                if valid_pages_total == 0:
                    raise _video_search_error(err_msg, kw_list)
                problem = f"第 {page} 页接口报错：{err_msg}"
                break

            valid_pages_total += 1
            objects = inner["objectList"]
            pages_done = page
            for entry in objects:
                work = _normalize_search_work(entry, kw, captured)
                if not work:
                    continue
                scanned += 1
                day_str = work["发布日期"]
                if not min_day or day_str < min_day:
                    min_day = day_str
                if not max_day or day_str > max_day:
                    max_day = day_str
                if not in_range(parse_date(day_str), start, end):
                    continue
                matched += 1
                wid = work["作品ID"]
                if wid in deduped:
                    _merge_work(deduped[wid], work)
                else:
                    deduped[wid] = work

            say(f"[{kw}] 第 {page} 页：{len(objects)} 条原始结果，累计范围内 {len(deduped)} 条")

            new_marker = inner.get("lastBuff") or inner.get("lastBuffer") or ""
            cont = inner.get("objectContinueFlag") if "objectContinueFlag" in inner else inner.get("continueFlag")
            if (cont is not None and not cont) or not new_marker:
                finished = True
                break
            if new_marker == marker or new_marker in seen_markers:
                problem = "接口给的下一页位置重复了，后面的结果可能没拿到"
                break
            seen_markers.add(new_marker)
            marker = new_marker
            if not objects:
                empty_streak += 1
                if empty_streak >= 3:
                    problem = "连续 3 页没有返回结果，已停止翻页"
                    break
                continue
            empty_streak = 0

        if not finished and not problem and pages_done >= pages:
            notes.append(f"关键词「{kw}」已按每词上限翻完 {pages_done} 页（后面可能还有更多结果）")
        elif problem:
            detail = scrub(f"关键词「{kw}」{problem}")
            notes.append(detail)
            abnormal_errors.append(detail)

        kw_stats.append({
            "关键词": kw,
            "翻页数": pages_done,
            "扫描视频数": scanned,
            "日期范围内": matched,
            "最早发布日期": min_day,
            "最晚发布日期": max_day,
            "已翻完": finished,
            "说明": scrub(problem) if problem else (
                "已翻完" if finished else f"达到 {pages} 页上限"
            ),
        })

    if abnormal_errors:
        error = _video_search_error(abnormal_errors[0], kw_list)
        if folder_path is not None and ((folder_path / RADAR_RESULT_NAME).exists()
                or excel.radar_target_path(folder_path, default_excel_name(kw_list)).is_file()):
            error.payload["说明"] = "搜索中途失败，已保留原来的雷达结果和 Excel"
            raise error
        if not deduped:
            raise error

    return _finalize_radar_output(
        folder=folder,
        keywords=kw_list,
        start=start,
        end=end,
        sort_by=sort_by,
        top=top,
        no_excel=no_excel,
        deduped=deduped,
        captured=captured,
        source_label="关键词搜视频（搜索方式 19）",
        kw_stats=kw_stats,
        notes=notes,
        fallback=_fallback_advice(kw_list) if abnormal_errors else None,
    )


def _web_tags(entry):
    desc = entry.get("objectDesc") or {}
    tags = []
    for source in (entry, desc):
        for field in ("hashtags", "hashTags", "topics", "topicList", "tagList"):
            values = source.get(field)
            if isinstance(values, list):
                for item in values:
                    if isinstance(item, dict):
                        item = item.get("name") or item.get("topicName") or item.get("tagName")
                    if isinstance(item, str):
                        tags.append(clean_highlight(item))
    return _dedupe_list(tags)


def _finalize_radar_output(folder, keywords, start, end, sort_by, top, no_excel, deduped,
                           captured, source_label, kw_stats, notes, fallback=None, account_labels=None):
    folder_path = Path(folder).expanduser().resolve()
    radar_path = _assert_safe_child(folder_path, folder_path / RADAR_RESULT_NAME)
    prev_data = None
    if radar_path.is_file():
        try:
            prev_data = json.loads(radar_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            prev_data = None

    if account_labels is None:
        excel_filename = _resolve_excel_filename(keywords, prev_data)
    else:
        known = next((name for name in account_labels if name), "博主")
        suffix = f"等{len(account_labels)}位博主" if len(account_labels) > 1 else ""
        excel_filename = f"选题雷达-{safe_name(known, max_len=20)}{suffix}-{today():%Y%m%d}.xlsx"
    ordered_all = excel.sort_radar_ids(deduped, list(deduped.keys()), sort_by)
    shown_ids = ordered_all[:top] if top > 0 else list(ordered_all)
    works_ordered = {wid: deduped[wid] for wid in ordered_all}

    clean_notes = [scrub(n) for n in (notes or []) if n]
    clean_stats = []
    for item in kw_stats or []:
        entry = dict(item)
        if entry.get("说明"):
            entry["说明"] = scrub(entry["说明"])
        clean_stats.append(entry)

    radar_data = {
        "版本": 1,
        "模式": "选题雷达",
        "搜索关键词": keywords,
        "来源": source_label,
        "范围": range_label(start, end),
        "开始日期": start.isoformat() if start else None,
        "结束日期": end.isoformat() if end else None,
        "主排序": sort_by,
        "截取前N条": top,
        "当前表作品ID": shown_ids,
        "Excel文件名": excel_filename,
        "抓取时间": captured,
        "各关键词统计": clean_stats,
        "提醒": "；".join(clean_notes),
        "作品": works_ordered,
    }
    if clean_notes:
        radar_data.update({"结果不完整": True, "不完整原因": clean_notes})
    if fallback:
        radar_data["备用方案"] = fallback

    # 备用方案没找到作品时保留已有专题，也没有必要生成新的空表或覆盖旧结果。
    save_output = bool(works_ordered) or account_labels is None
    excel_result = None
    if save_output:
        folder_path.mkdir(parents=True, exist_ok=True)
        if no_excel:
            previous_filename = (prev_data or {}).get("Excel文件名") or excel_filename
            previous_path = folder_path / Path(previous_filename).name
            if previous_path.is_file() or excel.radar_target_path(folder_path, previous_filename).is_file():
                # 磁盘上的表仍是上一轮，以作品 ID 选取，直到重新生成雷达表。
                radar_data["当前表作品ID"] = None
        else:
            # 只读取素材状态用于出表，已有视频、文稿和素材清单保持原样。
            manifest = None
            if Manifest.exists(folder_path):
                manifest = Manifest.load(folder_path)
                manifest.refresh_files()
            excel_result = excel.build_radar(folder_path, radar_data, manifest=manifest, sort_by=sort_by, top=top)
            radar_data["Excel文件名"] = Path(excel_result["Excel"]).name
            radar_data["当前表作品ID"] = excel_result["当前表作品ID"]
        atomic_write_json(radar_path, radar_data)

    preview_ids = shown_ids[:20]
    total_scanned = sum(item.get("扫描视频数", 0) for item in clean_stats)
    summary = {
        "可用": True,
        "搜索关键词": keywords,
        "范围": range_label(start, end),
        "主排序": excel.RADAR_SORTS[sort_by][0],
        "抓取时间": captured,
        "扫描视频总数": total_scanned,
        "去重并筛选后总数": len(ordered_all),
        "各关键词统计": clean_stats,
        "雷达结果文件": str(radar_path) if save_output else None,
        "Excel": excel_result,
        "结果预览": _preview_radar_rows(works_ordered, preview_ids),
    }
    if top > 0:
        summary["导出前N条"] = len(shown_ids)
    if clean_notes:
        summary.update({"结果不完整": True, "不完整原因": clean_notes, "提醒": "；".join(clean_notes)})
    if fallback:
        summary["备用方案"] = fallback
    if radar_data["当前表作品ID"] is None:
        summary["挑选说明"] = "本次只更新了雷达结果。请用 --ids 按作品ID挑选，或先运行 search excel 刷新表格"
    if len(ordered_all) == 0:
        if account_labels is not None:
            latest = [f"{s['博主']}最近一条为 {s['最晚发布日期']}" for s in clean_stats if s.get("最晚发布日期")]
            extra = f"（{'；'.join(latest)}）" if latest else ""
            summary["空结果说明"] = f"所选日期内没有找到视频，共扫描 {total_scanned} 条{extra}。本次没有生成 Excel，可以放宽日期再试"
        else:
            spans = [f"{s['关键词']}: {s['最早发布日期']}~{s['最晚发布日期']}"
                     for s in clean_stats if s.get("最早发布日期")]
            extra = f"（搜到的日期集中在 {'；'.join(spans)}）" if spans else ""
            summary["空结果说明"] = (
                f"接口正常，共扫描 {total_scanned} 条视频，但发布日期都不在 {range_label(start, end)} 内{extra}。"
                "可以放宽日期范围或增加翻页数再试"
            )
    return summary


def _assert_safe_child(root, path):
    root_resolved = Path(root).expanduser().resolve()
    check = Path(path)
    while True:
        if check.is_symlink():
            raise UserError("只允许写入素材目录内的子目录。")
        if check == root_resolved or check == check.parent:
            break
        check = check.parent
    resolved = Path(path).resolve()
    if resolved != root_resolved and root_resolved not in resolved.parents:
        raise UserError("只允许写入素材目录内的子目录。")
    return resolved


def _claim_radar_folder(material_root, keywords, *, folder_name=None, existing_folder=None):
    root = Path(material_root).expanduser().resolve()
    if existing_folder is not None:
        existing = _assert_safe_child(root, existing_folder)
        if existing != root:
            if Manifest.exists(existing):
                existing_manifest = Manifest.load(existing)
                account = existing_manifest.data.get("账号") or {}
                if existing_manifest.is_radar or not account.get("username"):
                    existing.mkdir(parents=False, exist_ok=True)
                    return existing
            else:
                existing.mkdir(parents=False, exist_ok=True)
                return existing
    if folder_name:
        base_name = safe_name(folder_name, max_len=60)
    else:
        excel_name = default_excel_name(keywords)
        base_name = excel_name[:-5] if excel_name.endswith(".xlsx") else excel_name
    index = 1
    while True:
        name = base_name if index == 1 else f"{base_name}-{index}"
        candidate = _assert_safe_child(root, root / name)
        try:
            candidate.mkdir(parents=False, exist_ok=False)
            return candidate
        except FileExistsError:
            index += 1


def materialize_radar_folder(material_root, search_result, *, folder_name=None, existing_folder=None,
                             on_folder_chosen=None):
    """把内存里的搜索结果按技能同格式落盘到素材目录，供下载、转写与技能 status 共同识别。"""
    if not isinstance(search_result, dict):
        raise UserError("搜索结果格式无效，无法建立素材目录")
    works_raw = search_result.get("作品") or {}
    if not works_raw:
        raise UserError("当前搜索结果里没有视频，不需要建立素材目录")

    root = Path(material_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    keywords = list(search_result.get("搜索关键词") or [])
    radar_folder = _claim_radar_folder(
        root, keywords, folder_name=folder_name, existing_folder=existing_folder,
    )
    radar_folder = _assert_safe_child(root, radar_folder)
    radar_path = _assert_safe_child(root, radar_folder / RADAR_RESULT_NAME)
    _assert_safe_child(root, Manifest.path_for(radar_folder))
    if on_folder_chosen:
        on_folder_chosen(radar_folder)

    prev_data = None
    if radar_path.is_file():
        try:
            prev_data = json.loads(radar_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            prev_data = None

    captured = search_result.get("抓取时间") or now().isoformat()
    sort_by = search_result.get("主排序") or "forward"
    clean_works = {}
    for wid, work in works_raw.items():
        wid_str = str(wid)
        entry = dict(work)
        entry["作品ID"] = wid_str
        clean_works[wid_str] = entry

    merged_works = dict((prev_data or {}).get("作品") or {})
    for wid_str, sanitized in clean_works.items():
        if wid_str in merged_works:
            existing_work = dict(merged_works[wid_str])
            for k, v in sanitized.items():
                if v is not None and v != "":
                    existing_work[k] = v
            merged_works[wid_str] = existing_work
        else:
            merged_works[wid_str] = sanitized

    ordered_all = excel.sort_radar_ids(merged_works, list(merged_works.keys()), sort_by)
    works_ordered = {wid: sanitize_work_metadata(merged_works[wid]) for wid in ordered_all}

    clean_notes = [scrub(n) for n in (search_result.get("不完整原因") or []) if n]
    clean_stats = []
    for item in search_result.get("各关键词统计") or []:
        entry = sanitize_radar_value(dict(item))
        if entry.get("说明"):
            entry["说明"] = scrub(entry["说明"])
        clean_stats.append(entry)

    excel_filename = (prev_data or {}).get("Excel文件名") or default_excel_name(keywords)
    radar_data = {
        "版本": 1,
        "模式": "选题雷达",
        "搜索关键词": keywords,
        "来源": search_result.get("来源") or "关键词搜视频（搜索方式 19）",
        "范围": search_result.get("范围") or "",
        "开始日期": search_result.get("开始日期"),
        "结束日期": search_result.get("结束日期"),
        "主排序": sort_by,
        "截取前N条": 0,
        "当前表作品ID": list(works_ordered.keys()),
        "Excel文件名": excel_filename,
        "抓取时间": captured,
        "各关键词统计": clean_stats,
        "提醒": scrub(search_result.get("提醒") or ("；".join(clean_notes) if clean_notes else "")),
        "作品": works_ordered,
    }
    if clean_notes or search_result.get("结果不完整"):
        radar_data["结果不完整"] = True
        if clean_notes:
            radar_data["不完整原因"] = clean_notes

    with editing(radar_folder, create=True) as manifest:
        manifest.bind_radar(keywords)
        for wid_str, work in works_ordered.items():
            info = {
                k: v for k, v in work.items()
                if k not in ("下载", "转写", "数据", "文件夹")
            }
            manifest.upsert(info)
            counts = current_counts(work.get("数据"))
            manifest.set_counts(
                wid_str,
                {k: counts.get(k) for k in ("点赞", "评论", "转发", "红心")},
                counts.get("抓取时间") or captured,
            )
            manifest.assign_folder(wid_str, radar_folder_name(work))
        manifest.log("工作台落盘", f"写入 {len(works_ordered)} 条搜索结果")

    atomic_write_json(radar_path, sanitize_radar_value(radar_data))
    return {
        "folder": radar_folder,
        "rel_folder": radar_folder.relative_to(root).as_posix(),
        "radar_path": radar_path,
    }


# ---------------- 关键词搜博主（不落盘） ----------------

def search_accounts(keyword, pages=2, api=None, checkpoint=None):
    kw = str(keyword or "").strip()
    if not kw:
        raise UserError("请提供要搜博主的关键词")
    pages = int(pages)
    if pages < 1:
        raise UserError("翻页数至少为 1")
    if pages > MAX_TOTAL_PAGES:
        raise UserError(f"一次最多翻 {MAX_TOTAL_PAGES} 页")

    def pause(delay=0):
        if checkpoint is not None:
            checkpoint(delay)
        elif delay:
            time.sleep(delay)

    api = api or Api()
    api.require_channels()
    marker = ""
    seen_markers = set()
    accounts = {}
    pages_done = 0
    finished = False
    problem = ""

    try:
        for page in range(1, pages + 1):
            if page > 1:
                pause(MIN_PAUSE_SECONDS)
            pause()
            raw = api.search_raw(kw, next_marker=marker)
            if not isinstance(raw, dict):
                raise UserError("搜博主接口返回结构异常")
            if raw.get("errCode") not in (0, None):
                err_msg = scrub(raw.get("errMsg") or f"错误码 {raw.get('errCode')}")
                if page == 1:
                    raise UserError(f"搜博主暂时不可用：{err_msg}")
                problem = f"第 {page} 页接口报错：{err_msg}"
                break
            inner = raw.get("data") if isinstance(raw.get("data"), dict) else raw
            if inner.get("errCode") not in (0, None):
                err_msg = scrub(inner.get("errMsg") or f"错误码 {inner.get('errCode')}")
                if page == 1:
                    raise UserError(f"搜博主暂时不可用：{err_msg}")
                problem = f"第 {page} 页接口报错：{err_msg}"
                break
            if "infoList" not in inner or not isinstance(inner.get("infoList"), list):
                if page == 1:
                    raise UserError("搜博主接口返回格式异常（缺少账号列表）")
                problem = f"第 {page} 页返回缺少账号列表"
                break
            info_list = inner["infoList"]
            pages_done = page
            for item in info_list:
                contact = item.get("contact") if isinstance(item, dict) else None
                if not isinstance(contact, dict):
                    contact = item if isinstance(item, dict) else {}
                username = str(contact.get("username") or "").strip()
                if not username or username in accounts:
                    continue
                auth_info = contact.get("authInfo")
                auth_info = auth_info if isinstance(auth_info, dict) else {}
                auth = item.get("highlightProfession") or auth_info.get("authProfession") or ""
                icon = auth_info.get("authIconUrl") or auth_info.get("authIcon") or ""
                if isinstance(icon, dict):
                    icon = icon.get("url") or ""
                auth_type = str(auth_info.get("authType") or "").casefold()
                auth_kind = ""
                if auth_type in ("enterprise", "organization", "company", "institution", "企业", "机构"):
                    auth_kind = "organization"
                elif auth_type in ("personal", "individual", "creator", "profession", "个人", "职业"):
                    auth_kind = "personal"
                accounts[username] = {
                    "昵称": clean_highlight(contact.get("nickname") or ""),
                    "简介": clean_highlight(contact.get("signature") or ""),
                    "认证": clean_highlight(auth),
                    "username": username,
                    "headUrl": str(contact.get("headUrl") or ""),
                    "authIcon": icon if isinstance(icon, str) and icon.startswith(("https://", "http://")) else "",
                    "authKind": auth_kind,
                }
            new_marker = inner.get("lastBuff") or inner.get("lastBuffer") or ""
            cont = inner.get("infoContinueFlag") if "infoContinueFlag" in inner else inner.get("continueFlag")
            if (cont is not None and not cont) or not new_marker:
                finished = True
                break
            if new_marker == marker or new_marker in seen_markers:
                problem = "接口给的下一页位置重复了，后面可能还有没拿到的账号"
                break
            seen_markers.add(new_marker)
            marker = new_marker
    except PageDisconnected as error:
        if not accounts:
            raise
        problem = scrub(error)

    needle = kw.casefold()
    if kw.isascii() and re.search(r"[a-z]", needle):
        pattern = re.compile(r"(?<![a-z])" + re.escape(kw), re.IGNORECASE | re.ASCII)
        matches = [account for account in accounts.values() if pattern.search(account["昵称"])]
    else:
        matches = [account for account in accounts.values() if needle in account["昵称"].casefold()]
    count_note = f"微信返回 {len(accounts)} 个，昵称含关键词 {len(matches)} 个"
    if not matches:
        count_note += "。当前没有符合条件的账号，可以换个关键词再试"

    result = {
        "关键词": kw,
        "翻页数": pages_done,
        "已翻完": finished,
        "微信返回账号数": len(accounts),
        "候选账号数": len(matches),
        "候选账号": matches,
        "筛选说明": count_note,
        "提醒": "把昵称、认证和简介列给用户确认要哪几个；不要凭感觉挑，也不保存简介里的联系方式",
    }
    if problem:
        result["翻页提醒"] = problem
    return result


def mark_similar_accounts(accounts):
    """给候选博主标出是否存在同名或名称互为包含的相似账号，提醒用户按认证区分。"""
    items = [dict(acc) for acc in (accounts or [])]
    norms = [re.sub(r"\s+", "", str(item.get("昵称") or "").casefold()) for item in items]
    for i, item in enumerate(items):
        ni = norms[i]
        similar = False
        if ni:
            for j, nj in enumerate(norms):
                if i != j and nj and (ni == nj or ni in nj or nj in ni):
                    similar = True
                    break
        item["相似"] = similar
    return items


# ---------------- 网页工作台：按博主池合并刷新（不自动落盘） ----------------

def search_by_accounts_web(usernames, start, end, sort_by="forward", *, include_pinned=False,
                           labels_by_username=None, api=None, checkpoint=None, finish_checkpoint=None,
                           on_progress=None, include_cover=False, per_account_limit=50):
    """按选定博主批量拉取作品，单博主失败不挡其余博主，结果留在内存直到下载/出稿。"""
    user_list = _dedupe_list(usernames)
    if not user_list:
        raise UserError("请至少选择一位要拉取的博主")
    if sort_by not in excel.RADAR_SORTS:
        raise UserError("排序只能选：forward（转发）、fav（红心）、like（点赞）、comment（评论）、date（发布日期）")
    if type(per_account_limit) is not int or not 1 <= per_account_limit <= 500:
        raise UserError("每位博主最多拉取 1 到 500 条")

    def pause(delay=0):
        if checkpoint is not None:
            checkpoint(delay)
        elif delay:
            time.sleep(delay)

    def finish_pause(delay=0):
        if finish_checkpoint is not None:
            finish_checkpoint(delay)
        else:
            pause(delay)

    api = api or Api()
    api.require_channels()
    captured = now().isoformat()
    deduped = {}
    stats = []
    notes = []
    failed = []
    labels = []
    pinned_outside = 0
    total = len(user_list)
    hint_map = dict(labels_by_username or {})
    page_disconnected = False

    def stop_for_disconnect(start_index, error):
        nonlocal page_disconnected
        page_disconnected = True
        reason = scrub(error)
        for remaining in range(start_index, total):
            remaining_username = user_list[remaining]
            label = str(hint_map.get(remaining_username) or "").strip() or f"博主 {remaining + 1}"
            failed.append({"username": remaining_username, "博主": label, "原因": reason})
            notes.append(f"{label}：{reason}")
            labels.append(label)
            stats.append({
                "关键词": f"博主:{label}", "博主": label, "username": remaining_username,
                "翻页数": 0, "扫描视频数": 0, "日期范围内": 0,
                "最早发布日期": "", "最晚发布日期": "", "已翻完": False, "说明": reason,
            })

    for index, username in enumerate(user_list):
        try:
            if index > 0:
                pause(MIN_PAUSE_SECONDS)
            pause()
        except PageDisconnected as error:
            if not deduped:
                raise
            stop_for_disconnect(index, error)
            break
        fallback_label = str(hint_map.get(username) or "").strip() or f"博主 {index + 1}"
        if on_progress:
            on_progress({
                "bloggerIndex": index + 1,
                "bloggerTotal": total,
                "blogger": fallback_label,
                "found": len(deduped),
                "failedCount": len(failed),
            })
        try:
            fetch_kwargs = {
                "max_pages": 500,
                "pause": MIN_PAUSE_SECONDS,
                "include_pinned": include_pinned,
                "max_results": per_account_limit,
            }
            if checkpoint is not None:
                try:
                    sig = inspect.signature(api.fetch_feeds)
                    if "checkpoint" in sig.parameters or any(
                        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                    ):
                        fetch_kwargs["checkpoint"] = checkpoint
                except (TypeError, ValueError):
                    pass
            entries, info = api.fetch_feeds(username, start, end, **fetch_kwargs)
            if info.get("网页已断开"):
                page_disconnected = True
        except PageDisconnected as error:
            if not deduped:
                raise
            stop_for_disconnect(index, error)
            break
        except (UserError, OSError, ValueError) as err:
            finish_pause()
            reason = scrub(err)
            failed.append({"username": username, "博主": fallback_label, "原因": reason})
            notes.append(f"{fallback_label}：{reason}")
            labels.append(fallback_label)
            stats.append({
                "关键词": f"博主:{fallback_label}",
                "博主": fallback_label,
                "username": username,
                "翻页数": 0,
                "扫描视频数": 0,
                "日期范围内": 0,
                "最早发布日期": "",
                "最晚发布日期": "",
                "已翻完": False,
                "说明": reason,
            })
            continue

        finish_pause()
        nickname = clean_highlight(info.get("博主昵称") or "")
        if not nickname and entries:
            nickname = clean_highlight(((entries[0].get("contact") or {}).get("nickname")) or "")
        label = nickname or fallback_label
        tag = f"博主:{label}"
        labels.append(label)
        matched = 0
        min_day = ""
        max_day = ""
        recent_entries = sorted(entries, key=lambda item: int(item.get("createtime") or 0), reverse=True)
        if include_pinned:
            pinned_ids = set(info.get("置顶作品ID") or [])
            recent_entries = ([entry for entry in recent_entries if str(entry.get("id")) in pinned_ids]
                              + [entry for entry in recent_entries if str(entry.get("id")) not in pinned_ids])
        for entry in recent_entries[:per_account_limit]:
            work = _normalize_search_work(entry, tag, captured, include_cover=include_cover)
            if not work:
                continue
            if not work["博主username"]:
                work["博主username"] = username
            day_str = work["发布日期"]
            if not min_day or day_str < min_day:
                min_day = day_str
            if not max_day or day_str > max_day:
                max_day = day_str
            matched += 1
            wid = work["作品ID"]
            if wid in deduped:
                _merge_work(deduped[wid], work)
            else:
                deduped[wid] = work

        outside = info.get("置顶作品") or []
        if outside:
            pinned_outside += len(outside)
        incomplete_reason = ""
        if not info.get("已翻完", True):
            incomplete_reason = scrub(info.get("提醒") or "未翻完，结果可能不完整")
            failed.append({"username": username, "博主": label, "原因": incomplete_reason})
            notes.append(f"{label}：{incomplete_reason}")
        elif info.get("提醒") and "置顶" not in str(info.get("提醒")):
            notes.append(f"{label}：{scrub(info['提醒'])}")
        if not matched:
            min_day = max_day = info.get("最新发布日期") or ""
        stat_row = {
            "关键词": tag,
            "博主": label,
            "username": username,
            "翻页数": info.get("翻页数", 0),
            "扫描视频数": info.get("扫描作品数", 0),
            "日期范围内": matched,
            "最早发布日期": min_day,
            "最晚发布日期": max_day,
            "已翻完": info.get("已翻完", False),
            "置顶旧作品数": len(outside),
        }
        if incomplete_reason:
            stat_row["说明"] = incomplete_reason
        stats.append(stat_row)

    ordered_ids = sort_web_radar_ids(deduped, list(deduped), sort_by)
    kept_works = {wid: deduped[wid] for wid in ordered_ids}
    ok_count = total - len(failed)
    if failed:
        summary_note = f"已刷新 {ok_count}/{total} 位博主，{len(failed)} 位未完成，共 {len(kept_works)} 条作品"
    else:
        summary_note = f"已刷新 {total} 位博主，共 {len(kept_works)} 条作品"
    if pinned_outside and not include_pinned:
        summary_note += f"（另有 {pinned_outside} 条日期范围外的置顶旧作品未算进来）"

    return {
        "模式": "选题雷达",
        "搜索关键词": labels,
        "来源": "按对标博主刷新",
        "范围": range_label(start, end),
        "主排序": sort_by,
        "抓取时间": captured,
        "作品": kept_works,
        "停止原因": "partial" if failed else "exhausted",
        "网页已断开": page_disconnected,
        "各关键词统计": stats,
        "失败博主": failed,
        "置顶旧作品数": pinned_outside,
        "置顶已算进来": bool(include_pinned),
        "提醒": summary_note,
        "结果不完整": bool(failed),
        "不完整原因": [f"{f['博主']}：{f['原因']}" for f in failed],
    }


# ---------------- 备用方案：按选定博主合并拉表 ----------------

def search_by_accounts(usernames, start, end, folder, sort_by="forward", top=0, no_excel=False, api=None):
    user_list = _dedupe_list(usernames)
    if not user_list:
        raise UserError("请至少提供一个博主的完整 username")
    if sort_by not in excel.RADAR_SORTS:
        raise UserError("排序只能选：forward（转发）、fav（红心）、like（点赞）、comment（评论）、date（发布日期）")
    top = int(top or 0)
    if top < 0:
        raise UserError("--top 不能小于 0")
    _check_radar_folder(folder)

    api = api or Api()
    api.require_channels()
    captured = now().isoformat()
    deduped = {}
    stats = []
    notes = []
    labels = []
    account_labels = []

    for index, username in enumerate(user_list):
        if index > 0:
            time.sleep(MIN_PAUSE_SECONDS)
        entries, info = api.fetch_feeds(username, start, end, max_pages=10, pause=MIN_PAUSE_SECONDS)
        nickname = clean_highlight(info.get("博主昵称") or "")
        if not nickname and entries:
            nickname = clean_highlight(((entries[0].get("contact") or {}).get("nickname")) or "")
        account_labels.append(nickname)
        label = nickname or f"博主 {index + 1}"
        tag = f"博主:{label}"
        labels.append(label)
        matched = 0
        min_day = ""
        max_day = ""
        for entry in entries:
            work = _normalize_search_work(entry, tag, captured)
            if not work:
                continue
            if not work["博主username"]:
                work["博主username"] = username
            day_str = work["发布日期"]
            if not min_day or day_str < min_day:
                min_day = day_str
            if not max_day or day_str > max_day:
                max_day = day_str
            matched += 1
            wid = work["作品ID"]
            if wid in deduped:
                _merge_work(deduped[wid], work)
            else:
                deduped[wid] = work
        if info.get("提醒"):
            notes.append(f"{label}：{info['提醒']}")
        if not matched:
            min_day = max_day = info.get("最新发布日期") or ""
        stats.append({
            "关键词": tag,
            "博主": label,
            "username": username,
            "翻页数": info.get("翻页数", 0),
            "扫描视频数": info.get("扫描作品数", 0),
            "日期范围内": matched,
            "最早发布日期": min_day,
            "最晚发布日期": max_day,
            "已翻完": info.get("已翻完", False),
        })

    return _finalize_radar_output(
        folder=folder,
        keywords=labels,
        start=start,
        end=end,
        sort_by=sort_by,
        top=top,
        no_excel=no_excel,
        deduped=deduped,
        captured=captured,
        source_label="按选定博主合并抓取（备用方案）",
        kw_stats=stats,
        notes=notes,
        account_labels=account_labels,
    )


# ---------------- 挑中视频下载与重试 ----------------

def _load_radar_data(folder):
    folder = Path(folder).expanduser().resolve()
    radar_path = _assert_safe_child(folder, folder / RADAR_RESULT_NAME)
    if not radar_path.is_file():
        raise UserError(f"{folder} 里还没有 {RADAR_RESULT_NAME}，请先运行关键词搜索")
    return folder, json.loads(radar_path.read_text(encoding="utf-8"))


_PICK_REFRESH_HINT = "当前 Excel 与雷达结果的序号对不上。请用 --ids 按作品ID挑选，或先运行 search excel 刷新表格"


def _resolve_picked(radar_data, pick="", ids=""):
    works_map = radar_data.get("作品") or {}
    if not works_map:
        raise UserError("雷达结果里没有视频")
    sort_by = radar_data.get("主排序") or "forward"
    top = int(radar_data.get("截取前N条") or 0)
    if "当前表作品ID" in radar_data:
        shown = radar_data["当前表作品ID"]
        ordered_ids = [str(wid) for wid in (shown or [])]
        if shown is None or any(wid not in works_map for wid in ordered_ids):
            if pick:
                raise UserError(_PICK_REFRESH_HINT)
            ordered_ids = []
    else:
        all_ids = excel.sort_radar_ids(works_map, list(works_map.keys()), sort_by)
        ordered_ids = all_ids[:top] if top > 0 else all_ids

    chosen = []
    seen = set()

    if pick:
        for token in str(pick).split(","):
            token = token.strip()
            if not token:
                continue
            if "-" in token:
                parts = token.split("-", 1)
                if not (parts[0].strip().isdigit() and parts[1].strip().isdigit()):
                    raise UserError(f"看不懂的序号范围：{token}，请写成例如 1,3,5 或 1-3")
                lo, hi = int(parts[0].strip()), int(parts[1].strip())
                if lo > hi:
                    raise UserError(f"序号范围不对：{token}")
                indices = list(range(lo, hi + 1))
            elif token.isdigit():
                indices = [int(token)]
            else:
                raise UserError(f"看不懂的序号：{token}，请填排名数字，例如 --pick 1,3,5")
            for idx in indices:
                if idx < 1 or idx > len(ordered_ids):
                    raise UserError(f"序号 {idx} 超出范围（当前表共有 {len(ordered_ids)} 条视频）")
                wid = ordered_ids[idx - 1]
                if wid not in seen:
                    seen.add(wid)
                    chosen.append(works_map[wid])

    if ids:
        for raw_id in str(ids).split(","):
            wid = raw_id.strip()
            if not wid:
                continue
            if wid not in works_map:
                raise UserError(f"在本次雷达结果里找不到作品ID：{wid}")
            if wid not in seen:
                seen.add(wid)
                chosen.append(works_map[wid])

    if not chosen:
        raise UserError("请用 --pick 指定排名序号（如 --pick 1,3,5）或用 --ids 指定作品ID")
    return chosen, ordered_ids


def _valid_downloadable(entry, expected_id=None):
    if not isinstance(entry, dict) or not entry.get("id"):
        return False
    if expected_id is not None and str(entry.get("id")) != str(expected_id):
        return False
    item = feeds.media(entry)
    return bool(item and (item.get("spec") or item.get("url")))


def _is_timeout_error(error):
    if not isinstance(error, ApiUnavailable):
        return False
    cause = error.__cause__
    reason = getattr(cause, "reason", cause)
    if isinstance(reason, TimeoutError):
        return True
    text = str(error).casefold()
    return any(cue in text for cue in ("超时", "秒内没有回应", "timed out", "timeout"))


def _fetch_fresh_entry(work_meta, api, order=None, *, before_fetch=None, memory_entries=None):
    """实时获取可下载的完整视频对象（只留在内存，不写文件）。"""
    wid = str(work_meta["作品ID"])
    if isinstance(memory_entries, dict):
        cached = memory_entries.get(wid)
        if _valid_downloadable(cached, expected_id=wid):
            return cached, "memory_parse_sph"
    nid = str(work_meta.get("objectNonceId") or "").strip()
    eid = str(work_meta.get("exportId") or "").strip()
    username = str(work_meta.get("博主username") or "").strip()
    pub_date = parse_date(work_meta["发布日期"]) if work_meta.get("发布日期") else None
    sph_url = ""
    for candidate_key in ("分享短链", "作品链接"):
        raw_link = str(work_meta.get(candidate_key) or "").strip()
        if not raw_link:
            continue
        parsed_links = extract_sph_links(raw_link, max_count=1).get("valid") or []
        if parsed_links:
            sph_url = parsed_links[0]["normalized"]
            break

    for method in (FETCH_ENTRY_ORDER if order is None else order):
        if method == "feed_profile":
            if wid and nid:
                if before_fetch:
                    before_fetch()
                try:
                    entry = api.fetch_feed_profile(oid=wid, nid=nid)
                    if _valid_downloadable(entry, expected_id=wid):
                        return entry, "feed_profile:oid_nid"
                except ApiUnavailable as err:
                    if not sph_url or not _is_timeout_error(err):
                        raise
                except UserError:
                    pass
            if eid:
                if before_fetch:
                    before_fetch()
                try:
                    entry = api.fetch_feed_profile(eid=eid)
                    if _valid_downloadable(entry, expected_id=wid):
                        return entry, "feed_profile:eid"
                except ApiUnavailable as err:
                    if not sph_url or not _is_timeout_error(err):
                        raise
                except UserError:
                    pass
        elif method == "account_feeds":
            if username and pub_date:
                try:
                    options = {"checkpoint": lambda delay: before_fetch() if not delay else None} if before_fetch else {}
                    entries, _ = api.fetch_feeds(username, pub_date, pub_date, max_pages=10, pause=0.2, **options)
                    for entry in entries:
                        if _valid_downloadable(entry, expected_id=wid):
                            return entry, "account_feeds"
                except ApiUnavailable as err:
                    if not sph_url or not _is_timeout_error(err):
                        raise
                except UserError:
                    pass
    if sph_url:
        if before_fetch:
            before_fetch()
        try:
            entry = api.parse_sph(sph_url)
            if _valid_downloadable(entry, expected_id=wid):
                return entry, "parse_sph"
        except (ApiUnavailable, PageDisconnected):
            raise
        except UserError as err:
            if _is_disconnected_error(err) or any(cue in str(err) for cue in _ABORT_PARSE_MESSAGES):
                raise
    raise UserError(
        f"没拿到作品「{work_meta.get('封面标题') or wid}」的最新下载地址"
        "（可能缺少作品定位标识、作品已删除，或接口暂不可用）"
    )


def radar_folder_name(work_meta):
    year, month, day = work_meta["发布日期"].split("-")
    blogger = safe_name(work_meta.get("博主") or "", max_len=14)
    title = safe_name(work_meta.get("封面标题") or "", max_len=28)
    return f"{int(month)}.{int(day)}-{blogger}-{title}"


def download_plan(folder, pick="", ids="", quality="standard", api=None, order=None, *, before_fetch=None,
                  existing_action="skip", memory_entries=None):
    if quality not in feeds.QUALITY_CHOICES:
        raise UserError("清晰度只能选：small（省空间）、standard（标准）、original（原画）")
    folder_path, radar_data = _load_radar_data(folder)
    picked, ordered_ids = _resolve_picked(radar_data, pick=pick, ids=ids)
    if pick:
        filename = radar_data.get("Excel文件名") or "选题雷达.xlsx"
        target = excel.radar_target_path(folder_path, filename)
        if target.is_file():
            table_matches = excel.radar_pick_matches(target, radar_data.get("主排序") or "forward", ordered_ids)
        else:
            table_matches = not (folder_path / Path(filename).name).is_file()
        if not table_matches:
            raise UserError(_PICK_REFRESH_HINT)
    table_rank = {wid: idx for idx, wid in enumerate(ordered_ids, 1)}
    api = api or Api()
    api.require_channels()
    tasks = api.list_tasks()
    manifest = Manifest.load(folder_path) if Manifest.exists(folder_path) else None
    by_work = download._tasks_by_work(tasks, [str(w["作品ID"]) for w in picked])

    rows = []
    todo = []
    total_size = 0
    for work_meta in picked:
        wid = str(work_meta["作品ID"])
        row = {
            "表中序号": table_rank.get(wid),
            "发布日期": work_meta.get("发布日期"),
            "博主": work_meta.get("博主"),
            "封面标题": work_meta.get("封面标题"),
            "转发量": (work_meta.get("数据") or {}).get("转发"),
            "作品ID": wid,
        }
        existing = None
        if manifest is not None and wid in manifest.works:
            existing = download._existing_file(manifest, manifest.works[wid], by_work[wid])

        if existing:
            probe_res = media.verify_download(existing, work_meta.get("时长秒") or 0)
            actual = probe_res.get("宽高") or ""
            if not probe_res.get("已检查"):
                row.update({"处理": "已有文件，但没法检查（缺 ffprobe），先不重下", "原因": probe_res.get("说明")})
            elif not probe_res.get("通过"):
                row.update({"处理": "已有文件验收不通过，用 search download-retry 重下", "原因": probe_res.get("说明") or "验收不通过"})
            else:
                entry, fetch_via = _fetch_fresh_entry(
                    work_meta, api, order=order, before_fetch=before_fetch, memory_entries=memory_entries,
                )
                spec, size_text, estimated = feeds.quality_plan(entry, quality)
                if download._height(actual) and download._height(size_text) and download._height(actual) < download._height(size_text):
                    row.update({"处理": "重新下载（已有的画质较低）", "已有画质": actual, "画质": size_text, "预计大小": human_size(estimated)})
                    todo.append((work_meta, entry, spec, size_text, fetch_via))
                    total_size += estimated
                else:
                    row.update({"处理": "已有，跳过", "已有文件": manifest.rel(existing), "已有画质": actual})
        else:
            active = [t for t in by_work[wid] if task_status_code(t) in TASK_ACTIVE | {TASK_PAUSED}]
            if active and existing_action != "duplicate":
                row.update({"处理": f"已有下载任务（{task_status_text(active[0])}），不重复建"})
            else:
                entry, fetch_via = _fetch_fresh_entry(
                    work_meta, api, order=order, before_fetch=before_fetch, memory_entries=memory_entries,
                )
                spec, size_text, estimated = feeds.quality_plan(entry, quality)
                row.update({"处理": "要下载", "画质": size_text, "预计大小": human_size(estimated), "获取方式": fetch_via})
                todo.append((work_meta, entry, spec, size_text, fetch_via))
                total_size += estimated
        rows.append(row)

    summary = {
        "数据目录": str(folder_path),
        "对照排序": excel.RADAR_SORTS.get(radar_data.get("主排序") or "forward", ("按转发量",))[0],
        "清晰度": feeds.QUALITY_CHOICES[quality],
        "挑中总数": len(picked),
        "挑中作品ID": [str(w["作品ID"]) for w in picked],
        "要下载": len(todo),
        "已有跳过": sum(1 for r in rows if r["处理"].startswith("已有，")),
        "已有任务": sum(1 for r in rows if r["处理"].startswith("已有下载任务")),
        "预计总大小": human_size(total_size),
        "明细": rows,
        "说明": "这只是预览，没有建任务。把要下载的数量、清晰度和预计大小告诉用户，确认后加 --confirm 执行",
    }
    return todo, radar_data, summary


def _clean_manifest_work(work_meta, entry):
    normalized = feeds.normalize(entry)
    normalized["博主"] = work_meta.get("博主") or clean_highlight(((entry.get("contact") or {}).get("nickname")) or "")
    normalized["博主username"] = work_meta.get("博主username") or str(((entry.get("contact") or {}).get("username")) or "")
    normalized["命中关键词"] = list(work_meta.get("命中关键词") or [])
    if work_meta.get("封面标题") and normalized.get("封面标题来源") != "平台短标题":
        normalized["封面标题"] = work_meta["封面标题"]
    if not normalized.get("作品链接") and work_meta.get("作品链接"):
        normalized["作品链接"] = work_meta["作品链接"]
    if work_meta.get("分享短链"):
        normalized["分享短链"] = work_meta["分享短链"]
    return sanitize_work_metadata(normalized)


def download_start(folder, pick="", ids="", quality="standard", api=None, order=None, existing_action="skip",
                   *, before_fetch=None, before_start=None, memory_entries=None):
    api = api or Api()
    todo, radar_data, summary = download_plan(
        folder, pick=pick, ids=ids, quality=quality, api=api, order=order,
        before_fetch=before_fetch, existing_action=existing_action, memory_entries=memory_entries,
    )
    if not todo:
        summary["结果"] = "没有需要下载的作品"
        summary["说明"] = "已确认下载，这次没有需要新建的任务"
        return summary

    folder_path = Path(folder).expanduser().resolve()
    objects = []
    with editing(folder_path, create=True) as manifest:
        manifest.bind_radar(radar_data.get("搜索关键词") or [])
        for work_meta, entry, spec, _size_text, _fetch_via in todo:
            wid = str(work_meta["作品ID"])
            clean_info = _clean_manifest_work(work_meta, entry)
            manifest.upsert(clean_info)
            counts = current_counts(work_meta.get("数据")) or feeds.counts(entry)
            captured = counts.get("抓取时间") or radar_data.get("抓取时间") or now().isoformat()
            manifest.set_counts(wid, {k: counts.get(k) for k in ("点赞", "评论", "转发", "红心")}, captured)
            sub = manifest.assign_folder(wid, radar_folder_name(work_meta))
            target = _assert_safe_child(folder_path, folder_path / sub)
            target.mkdir(parents=True, exist_ok=True)
            config = {"existing_action": existing_action}
            if spec:
                config["spec"] = spec
            objects.append({
                "platform": "wxchannels",
                "content": entry,
                "download_dir": str(target),
                "config": config,
                "auto_start": False,
            })

    results = api.create_tasks(objects)
    created, failures = [], []
    with editing(folder_path) as manifest:
        for index, (work_meta, _entry, spec, size_text, _fetch_via) in enumerate(todo):
            wid = str(work_meta["作品ID"])
            item = results[index] if index < len(results) else {"code": -1, "msg": "下载器没有返回这一条的结果"}
            data = item.get("data") or {}
            work = manifest.works[wid]
            if item.get("code") == 0 and data.get("id"):
                created.append(int(data["id"]))
                work["下载"] = {
                    "状态": "下载中",
                    "任务ID": int(data["id"]),
                    "清晰度": feeds.QUALITY_CHOICES[quality],
                    "规格": spec or "默认",
                    "预计宽高": size_text,
                    "开始时间": now().isoformat(),
                }
            else:
                reason = (
                    "下载器里已有同一条、同一清晰度的任务，没有重复建。需要重下时用 search download-retry"
                    if data.get("skipped")
                    else scrub(item.get("msg") or "创建失败")
                )
                failures.append({"作品ID": wid, "封面标题": work.get("封面标题"), "原因": reason})
                work["下载"] = {"状态": "失败", "原因": reason, "清晰度": feeds.QUALITY_CHOICES[quality]}
        manifest.log("雷达下载", f"新建 {len(created)} 个任务，失败 {len(failures)} 条")

    if created and before_start:
        before_start()
    start_results = api.start_tasks(created)
    not_started = [r for r in start_results if not r.get("success")]
    summary.update({
        "结果": "已开始下载" if len(not_started) < len(created) else "本次没有任务开始下载",
        "说明": f"已新建 {len(created)} 个下载任务，创建失败 {len(failures)} 条，启动失败 {len(not_started)} 条",
        "新建任务数": len(created),
        "创建失败": failures,
        "启动失败": [{"任务ID": r.get("task_id"), "原因": scrub(r.get("error") or "")} for r in not_started],
        "下一步": f'运行 `wxc.py download wait --folder "{folder_path}"` 跟进进度并验收，下完后运行 `env stop` 恢复网络',
    })
    return summary


def download_retry(folder, quality="standard", api=None, order=None):
    api = api or Api()
    folder_path = Path(folder).expanduser().resolve()
    manifest = Manifest.load(folder_path)
    if not manifest.is_radar:
        raise UserError("这个文件夹是单博主素材文件夹，请用 `wxc.py download retry`")
    failed = [wid for wid, w in manifest.works.items() if (w.get("下载") or {}).get("状态") in ("失败", "验收失败")]
    if not failed:
        return {"说明": "没有失败的作品"}

    radar_works = {}
    radar_path = _assert_safe_child(folder_path, folder_path / RADAR_RESULT_NAME)
    if radar_path.is_file():
        radar_works = (json.loads(radar_path.read_text(encoding="utf-8")).get("作品") or {})

    by_name = {name: key for key, name in feeds.QUALITY_CHOICES.items()}
    stamp = now().strftime("%Y%m%d-%H%M%S")
    objects, plans = [], []
    missing = []

    for wid in failed:
        work = manifest.works[wid]
        meta = dict(work)
        if wid in radar_works:
            meta.update({k: v for k, v in radar_works[wid].items() if v})
        try:
            entry, _ = _fetch_fresh_entry(meta, api, order=order)
        except UserError as err:
            missing.append({"作品ID": wid, "封面标题": work.get("封面标题"), "原因": scrub(err)})
            continue
        previous = work.get("下载") or {}
        chosen = by_name.get(previous.get("清晰度"), quality)
        spec, size_text, _ = feeds.quality_plan(entry, chosen)
        target = folder_path / work["文件夹"] / f"重试-{stamp}"
        target.mkdir(parents=True, exist_ok=True)
        config = {"existing_action": "duplicate"}
        if spec:
            config["spec"] = spec
        objects.append({"platform": "wxchannels", "content": entry, "download_dir": str(target), "config": config, "auto_start": True})
        plans.append((wid, chosen, spec, size_text, previous.get("MP4")))

    results = api.create_tasks(objects) if objects else []
    restarted, failures = [], []
    with editing(folder_path) as m:
        for (wid, chosen, spec, size_text, old_file), item in zip(plans, results):
            data = item.get("data") or {}
            if item.get("code") == 0 and data.get("id"):
                m.works[wid]["下载"] = {
                    "状态": "下载中",
                    "任务ID": int(data["id"]),
                    "清晰度": feeds.QUALITY_CHOICES[chosen],
                    "规格": spec or "默认",
                    "预计宽高": size_text,
                    "开始时间": now().isoformat(),
                    "说明": "重新获取地址后重试，下到单独的子文件夹",
                    "旧文件": old_file,
                }
                restarted.append(wid)
            else:
                failures.append({"封面标题": m.works[wid].get("封面标题"), "原因": scrub(item.get("msg") or "创建失败")})

    return {
        "重试": len(restarted),
        "重试失败": failures,
        "拿不到新地址": missing,
        "说明": "原来的文件没动；新文件下在作品文件夹里的“重试-时间”子文件夹",
        "下一步": f'运行 `wxc.py download wait --folder "{folder_path}"` 跟进',
    }


def download_retry_by_ids(folder, work_ids, quality="standard", api=None, order=None, *, before_fetch=None,
                          before_start=None):
    """只针对指定的作品 ID 列表重新获取地址并下载，绝不重下或改动其他条。"""
    if quality not in feeds.QUALITY_CHOICES:
        raise UserError("清晰度只能选：small（省空间）、standard（标准）、original（原画）")
    wanted = _dedupe_list(work_ids)
    if not wanted:
        raise UserError("请至少提供一个要重试的作品 ID")
    api = api or Api()
    folder_path = Path(folder).expanduser().resolve()
    manifest = Manifest.load(folder_path)
    if not manifest.is_radar:
        raise UserError("这个文件夹不是选题雷达目录")

    radar_works = {}
    radar_path = _assert_safe_child(folder_path, folder_path / RADAR_RESULT_NAME)
    if radar_path.is_file():
        radar_works = (json.loads(radar_path.read_text(encoding="utf-8")).get("作品") or {})

    by_name = {name: key for key, name in feeds.QUALITY_CHOICES.items()}
    stamp = now().strftime("%Y%m%d-%H%M%S")
    objects, plans = [], []
    missing = []

    for wid in wanted:
        if wid not in manifest.works:
            raise UserError(f"在素材清单里找不到作品 ID：{wid}")
        work = manifest.works[wid]
        meta = dict(work)
        if wid in radar_works:
            meta.update({k: v for k, v in radar_works[wid].items() if v})
        try:
            entry, _ = _fetch_fresh_entry(meta, api, order=order, before_fetch=before_fetch)
        except UserError as err:
            missing.append({"作品ID": wid, "封面标题": work.get("封面标题"), "原因": scrub(err)})
            continue
        previous = work.get("下载") or {}
        chosen = by_name.get(previous.get("清晰度"), quality)
        spec, size_text, _ = feeds.quality_plan(entry, chosen)
        sub = manifest.assign_folder(wid, radar_folder_name(meta))
        target = _assert_safe_child(folder_path, folder_path / sub / f"重试-{stamp}")
        target.mkdir(parents=True, exist_ok=True)
        config = {"existing_action": "duplicate"}
        if spec:
            config["spec"] = spec
        objects.append({
            "platform": "wxchannels",
            "content": entry,
            "download_dir": str(target),
            "config": config,
            "auto_start": True,
        })
        plans.append((wid, chosen, spec, size_text, previous.get("MP4")))

    if objects and before_start:
        before_start()
    results = api.create_tasks(objects) if objects else []
    restarted, failures = [], []
    task_map = {}
    with editing(folder_path) as m:
        for (wid, chosen, spec, size_text, old_file), item in zip(plans, results):
            data = item.get("data") or {}
            if item.get("code") == 0 and data.get("id"):
                tid = int(data["id"])
                m.works[wid]["下载"] = {
                    "状态": "下载中",
                    "任务ID": tid,
                    "清晰度": feeds.QUALITY_CHOICES[chosen],
                    "规格": spec or "默认",
                    "预计宽高": size_text,
                    "开始时间": now().isoformat(),
                    "说明": "按作品ID重试，下到单独的子文件夹",
                    "旧文件": old_file,
                }
                restarted.append(wid)
                task_map[wid] = tid
            else:
                reason = scrub(item.get("msg") or "创建失败")
                failures.append({"作品ID": wid, "封面标题": m.works[wid].get("封面标题"), "原因": reason})
                m.works[wid]["下载"] = {"状态": "失败", "原因": reason, "清晰度": feeds.QUALITY_CHOICES[chosen]}

    return {
        "重试": len(restarted),
        "任务映射": task_map,
        "重试失败": failures,
        "拿不到新地址": missing,
        "说明": "只重下选定的作品，原来的文件没动",
    }


_URL_TOKEN_RE = re.compile(r"https?://[^\s<>\"']+")
_TRAILING_URL_PUNCT = ".,;:!?)'\"\\]}>。，；：！？、）」】》’”"
_SPH_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_SPH_PATH_RE = re.compile(r"^/sph/([A-Za-z0-9_-]+)/?$")
_ABORT_PARSE_MESSAGES = ("已取消", "网页已断开", "超时", "休眠", "下载器意外退出")


def extract_sph_links(raw_text, max_count=50):
    """从粘贴文本中提取并规范化视频号短链接，去重并限制最多条数。"""
    text = str(raw_text or "")
    valid = []
    seen_valid = set()
    invalid = []
    seen_invalid = set()
    total_valid = 0

    for match in _URL_TOKEN_RE.finditer(text):
        raw_url = match.group(0).rstrip(_TRAILING_URL_PUNCT)
        if not raw_url:
            continue
        parsed = urllib.parse.urlsplit(raw_url)
        host = parsed.netloc.split(":", 1)[0].lower()
        normalized = ""
        if host == "weixin.qq.com":
            path_match = _SPH_PATH_RE.fullmatch(parsed.path or "")
            if path_match:
                normalized = f"https://weixin.qq.com/sph/{path_match.group(1)}"
        elif host == "channels.weixin.qq.com" and (parsed.path or "").rstrip("/") == "/finder-preview/pages/sph":
            ids = urllib.parse.parse_qs(parsed.query).get("id") or []
            sph_id = str(ids[0]).strip() if ids else ""
            if _SPH_ID_RE.fullmatch(sph_id):
                normalized = f"https://weixin.qq.com/sph/{sph_id}"

        if normalized:
            if normalized not in seen_valid:
                seen_valid.add(normalized)
                total_valid += 1
                if len(valid) < max_count:
                    valid.append({"raw": raw_url, "normalized": normalized})
        elif raw_url not in seen_invalid:
            seen_invalid.add(raw_url)
            invalid.append({"url": raw_url, "reason": "认不出来"})

    return {
        "valid": valid,
        "invalid": invalid,
        "truncated": total_valid > max_count,
        "total_valid": total_valid,
    }


def _is_disconnected_error(error):
    if isinstance(error, (ApiUnavailable, PageDisconnected)):
        return True
    msg = str(error or "")
    return "微信里的视频号页面还没连上" in msg


def parse_sph_links(valid_links, invalid_links=None, *, api=None, checkpoint=None,
                    finish_checkpoint=None, on_progress=None, include_cover=True):
    """批量调用下载器 parse_sph 解析视频号链接，返回与网页搜索同结构的作品结果。"""
    api = api or Api()
    captured = now().isoformat(timespec="seconds")
    items = list(valid_links or [])
    failed = [
        {"url": str(item.get("url") or ""), "reason": str(item.get("reason") or "认不出来")}
        for item in (invalid_links or [])
        if str(item.get("url") or "").strip()
    ]
    works = {}
    memory_entries = {}
    disconnected = False
    total = len(items)

    def pause(seconds=0):
        if checkpoint is not None:
            checkpoint(seconds)
        elif seconds:
            time.sleep(seconds)

    def report(completed):
        if on_progress:
            on_progress({
                "stage": "parse_links",
                "completed": completed,
                "total": total,
                "found": len(works),
                "failed": len(failed),
            })

    report(0)
    for idx, item in enumerate(items):
        pause()
        raw_url = str(item.get("raw") or item.get("normalized") or "").strip()
        target_url = str(item.get("normalized") or raw_url).strip()
        try:
            obj = api.parse_sph(target_url)
        except Exception as error:
            if _is_disconnected_error(error):
                disconnected = True
                for rest in items[idx:]:
                    rest_url = str(rest.get("raw") or rest.get("normalized") or "").strip()
                    if rest_url:
                        failed.append({"url": rest_url, "reason": "微信没连上"})
                report(total)
                break
            if isinstance(error, UserError):
                msg = str(error)
                if any(cue in msg for cue in _ABORT_PARSE_MESSAGES):
                    raise
                failed.append({"url": raw_url, "reason": "视频已删除或链接无效"})
                report(idx + 1)
                continue
            raise

        work = _normalize_search_work(obj, "", captured, include_cover=include_cover) if obj else None
        if work is None:
            failed.append({"url": raw_url, "reason": "视频已删除或链接无效"})
        else:
            work["话题"] = _web_tags(obj)
            work["分享短链"] = target_url
            if not work.get("作品链接"):
                work["作品链接"] = target_url
            wid = work["作品ID"]
            if _valid_downloadable(obj, expected_id=wid):
                memory_entries[wid] = obj
            if wid in works:
                _merge_work(works[wid], work)
            else:
                works[wid] = work
        report(idx + 1)

    if finish_checkpoint is not None:
        finish_checkpoint()
    elif checkpoint is not None:
        checkpoint()

    note = f"粘贴的链接 {len(works)} 条"
    if failed:
        note += f"，{len(failed)} 条没解析出来"
    return {
        "搜索关键词": ["粘贴的链接"],
        "日期范围": "",
        "抓取时间": captured,
        "提醒": note,
        "停止原因": "partial" if disconnected else "done",
        "不完整原因": ["微信没连上，部分链接没解析出来"] if disconnected else [],
        "作品": works,
        "失败链接": failed,
        "来源": "粘贴视频号链接",
        "_memory_entries": memory_entries,
    }
