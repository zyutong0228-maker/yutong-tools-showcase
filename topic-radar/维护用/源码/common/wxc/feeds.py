"""把下载器返回的原始作品整理成清单里用的字段，并计算清晰度选项。

只保留公开的作品信息和互动数据，不保留签名地址、token、decodeKey。
"""

import re
import urllib.parse

from .util import from_timestamp, safe_name

QUALITY_CHOICES = {
    "small": "省空间",
    "standard": "标准",
    "original": "原画",
}
DEFAULT_QUALITY = "standard"
# 2026-11-11 用 v261106 实测：按“原画”要的文件是 720x408、4.6MB（平台原片 1280x720、74MB），先关掉。
# 换了能正确下载原画的下载器版本后，改成 True 并真机验收。
ORIGINAL_ENABLED = False


def short_title(entry):
    desc = entry.get("objectDesc") or {}
    values = desc.get("shortTitle") or []
    if isinstance(values, list):
        for item in values:
            text = item.get("shortTitle") if isinstance(item, dict) else item
            if text and str(text).strip():
                return str(text).strip()
    return ""


def first_sentence(description):
    text = re.sub(r"#\S+", " ", description or "")
    text = text.strip().split("\n", 1)[0]
    parts = re.split(r"[。！？!?]", text, maxsplit=1)
    return re.sub(r"\s+", " ", parts[0]).strip()


def media(entry):
    items = (entry.get("objectDesc") or {}).get("media") or []
    return items[0] if items and isinstance(items[0], dict) else {}


def counts(entry):
    """互动数据。优先用顶层字段，缺失时用 objectExtend.monotonicData.countInfo。"""
    info = (((entry.get("objectExtend") or {}).get("monotonicData") or {}).get("countInfo")) or {}

    def pick(key):
        # 缺失或认不出的数字留空（None），不写成 0，免得影响排名和按转发量改名
        value = entry.get(key)
        if value is None or value == "":
            value = info.get(key)
        if value is None or value == "":
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    return {
        # 微信页面抽查：favCount 是大拇指，likeCount 是爱心。
        "点赞": pick("favCount"),
        "评论": pick("commentCount"),
        "转发": pick("forwardCount"),
        "红心": pick("likeCount"),
    }


def share_link(entry):
    export_id = (entry.get("objectExtend") or {}).get("exportId")
    if not export_id:
        return ""
    return "https://channels.weixin.qq.com/finder-preview/pages/feed?eid=" + urllib.parse.quote(export_id)


def specs(entry):
    result = []
    for spec in media(entry).get("spec") or []:
        if not isinstance(spec, dict) or not spec.get("fileFormat"):
            continue
        result.append({
            "规格": spec.get("fileFormat"),
            "宽": int(spec.get("width") or 0),
            "高": int(spec.get("height") or 0),
            "等级": int(spec.get("levelOrder") or 0),
            "视频码率": int(spec.get("videoBitrate") or 0),
            "音频码率": int(spec.get("audioBitrate") or 0),
            "编码": spec.get("codingFormat") or "",
        })
    return result


def normalize(entry):
    published = from_timestamp(entry.get("createtime"))
    description = (entry.get("objectDesc") or {}).get("description") or ""
    title = short_title(entry)
    title_source = "平台短标题"
    if not title:
        title = first_sentence(description)
        title_source = "描述第一句"
    item = media(entry)
    return {
        "作品ID": str(entry["id"]),
        "发布时间": published.isoformat(),
        "发布日期": published.date().isoformat(),
        "封面标题": title,
        "封面标题来源": title_source,
        "视频描述": description,
        "时长秒": int(item.get("videoPlayLen") or 0),
        "原画宽高": f"{int(item.get('width') or 0)}x{int(item.get('height') or 0)}",
        "原画大小": int(item.get("fileSize") or 0),
        "作品链接": share_link(entry),
        "类型": "视频" if int((entry.get("objectDesc") or {}).get("mediaType") or 4) == 4 else "图文或其他",
    }


def folder_name(work):
    """每条作品的文件夹名：月.日-封面标题（和 1 号目录的习惯一致，月日不补零）。"""
    year, month, day = work["发布日期"].split("-")
    return f"{int(month)}.{int(day)}-{safe_name(work['封面标题'])}"


def quality_plan(entry, quality):
    """返回 (传给下载器的 spec 配置, 预计宽高, 预计大小字节)。

    省空间：等级数字最大（画质最低）里码率最低的规格。
    标准：等级数字最小（画质最高的转码版）里码率最高的规格，通常 720p。
    原画：作者上传的原始文件，通常 1080p，文件大好几倍。
    """
    item = media(entry)
    duration = int(item.get("videoPlayLen") or 0)
    if quality == "original" and not ORIGINAL_ENABLED:
        from .util import UserError

        raise UserError("“原画”暂时用不了：现在这版下载器（v261106）实测拿到的是比标准还低的版本。请先选“标准”")
    if quality == "original":
        return "original", f"{int(item.get('width') or 0)}x{int(item.get('height') or 0)}", int(item.get("fileSize") or 0)
    candidates = [spec for spec in specs(entry) if spec["等级"] > 0]
    if not candidates:
        return "", "未知", 0
    if quality == "small":
        chosen = sorted(candidates, key=lambda s: (-s["等级"], s["视频码率"]))[0]
    else:
        chosen = sorted(candidates, key=lambda s: (s["等级"], -s["视频码率"]))[0]
    estimated = (chosen["视频码率"] + chosen["音频码率"]) * 1000 // 8 * duration
    return chosen["规格"], f"{chosen['宽']}x{chosen['高']}", estimated
