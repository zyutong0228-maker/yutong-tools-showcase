"""完成情况汇报：从素材清单和实际文件统计，没做完的逐条列出。

AI 向用户汇报时必须以这里的结果为准，有未完成条目时不能说“全部完成”。
"""

from pathlib import Path

from .manifest import RADAR_RESULT_NAME, Manifest, editing
from .util import read_json


def status(folder, refresh=True):
    folder_path = Path(folder).expanduser().resolve()
    if not Manifest.exists(folder_path) and (folder_path / RADAR_RESULT_NAME).is_file():
        radar_data = read_json(folder_path / RADAR_RESULT_NAME, {}) or {}
        keywords = "、".join(radar_data.get("搜索关键词") or []) or "多博主专题"
        works_map = radar_data.get("作品") or {}
        total = len(works_map)
        lines = [
            f"选题雷达：{keywords}",
            f"已搜到 {total} 条视频，尚未挑选下载",
            f"视频：未下载 {total} 条" if total else "视频：暂无",
            "识别：未开始",
            "文稿：未开始",
        ]
        if radar_data.get("提醒"):
            lines.append(f"提醒：{radar_data['提醒']}")
        return {
            "汇报": lines,
            "状态": "已搜到，尚未挑选下载",
            "作品数": total,
            "已下载": 0,
            "下载": {"未下载": total} if total else {},
            "识别": {"未开始": total} if total else {},
            "文稿": {"未开始": total} if total else {},
            "需处理明细": [],
            "需人工核对": [],
            "没有遗留问题": True,
            "下一步": f'先挑视频预览：wxc.py search download-plan --folder "{folder_path}" --pick 1,3',
        }
    with editing(folder_path) as manifest:
        if refresh:
            manifest.refresh_files()
        works = manifest.works
        total = len(works)
        with_data = sum(1 for w in works.values() if w.get("数据"))
        download_states, transcript_states, draft_states = {}, {}, {}
        unfinished = []
        review = []
        for wid in manifest.sorted_ids("日期"):
            work = works[wid]
            download = work.get("下载") or {}
            transcript = work.get("转写") or {}
            d_state = download.get("状态") or "未下载"
            t_state = transcript.get("状态") or "未开始"
            f_state = transcript.get("文稿状态") or "未开始"
            download_states[d_state] = download_states.get(d_state, 0) + 1
            transcript_states[t_state] = transcript_states.get(t_state, 0) + 1
            draft_states[f_state] = draft_states.get(f_state, 0) + 1
            problems = []
            if d_state not in ("已完成", "未下载"):
                problems.append(f"下载：{d_state}" + (f"（{download.get('原因') or download.get('验收')}）" if download.get("原因") or d_state == "验收失败" else ""))
            if download.get("MP4") and download.get("文件存在") is False:
                problems.append("视频文件不见了（可能被移动或删除）")
            if t_state == "失败":
                problems.append(f"转写失败：{transcript.get('失败原因')}")
            if transcript.get("语言") in ("混合或不确定", "不确定", "可能是粤语"):
                problems.append("语言还没确认：读稿判断后用 transcribe set-language 记下，拿不准就问用户")
            if problems:
                unfinished.append({"发布日期": work.get("发布日期"), "封面标题": work.get("封面标题"), "问题": problems})
            if transcript.get("人工核对说明"):
                review.append({"封面标题": work.get("封面标题"), "说明文件": transcript.get("人工核对说明")})
        account = manifest.data.get("账号") or {}
    downloaded = download_states.get("已完成", 0)
    if manifest.is_radar:
        keywords = "、".join(manifest.data.get("关键词") or []) or "多博主专题"
        head = f"选题雷达：{keywords}"
    else:
        head = f"账号：{account.get('昵称') or ''}（{account.get('username') or '未记录'}）"
    lines = [
        head,
        f"清单里共 {total} 条作品，{with_data} 条有互动数据",
        "视频：" + "，".join(f"{k} {v} 条" for k, v in download_states.items()),
        "识别：" + "，".join(f"{k} {v} 条" for k, v in transcript_states.items()),
        "文稿：" + "，".join(f"{k} {v} 条" for k, v in draft_states.items()),
    ]
    if unfinished:
        lines.append(f"有 {len(unfinished)} 条需要处理，见“需处理明细”")
    return {
        "汇报": lines,
        "作品数": total,
        "已下载": downloaded,
        "下载": download_states,
        "识别": transcript_states,
        "文稿": draft_states,
        "需处理明细": unfinished,
        "需人工核对": review,
        "没有遗留问题": not unfinished,
        "提醒": "是否“全部完成”要对照用户这次要的产物判断：要文稿时，“文稿”里不能还有“待整理”",
    }
