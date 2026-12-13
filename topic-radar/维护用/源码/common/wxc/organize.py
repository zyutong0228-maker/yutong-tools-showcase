"""整理文件：旧素材登记进清单、按转发量改文件夹名、撤销。

所有移动和改名都是“先出计划给用户看，确认后才执行”，执行时写一份整理记录，可以一键撤销。
不删除任何文件，目标已存在时停下来，不覆盖。
"""

import re
import shutil
from pathlib import Path

from . import feeds
from .manifest import (DRAFT_CANTONESE, DRAFT_MANDARIN, EXCEL_NAME, RAW_INFO, RAW_SRT, RAW_TXT, REVIEW_NOTES,
                       Manifest, editing)
from .reaction_migration import is_legacy_reaction_book
from .util import UserError, atomic_write_json, now, read_json

RECORD_DIR = ".整理记录"
_LEGACY_SUFFIXES = {
    "原始识别稿.txt": RAW_TXT,
    "原始识别稿.srt": RAW_SRT,
    "识别信息.json": RAW_INFO,
    "脚本文案.txt": DRAFT_MANDARIN,
    "粤语逐字稿.txt": DRAFT_CANTONESE,
    "需人工核对.txt": REVIEW_NOTES,
}
_FORWARD_PREFIX = re.compile(r"^\(转发\d+\)")


# ---------------- 移动计划的执行与撤销 ----------------

def _inside(folder, path):
    folder = Path(folder).resolve()
    path = Path(path).resolve()
    return path == folder or folder in path.parents


def _check_moves(moves, folder=None):
    targets = set()
    problems = []
    for src, dst in moves:
        if folder is not None and not (_inside(folder, src) and _inside(folder, dst)):
            problems.append(f"不在博主文件夹里，不动：{src} → {dst}")
        if not Path(src).exists():
            problems.append(f"原文件不存在：{src}")
        if Path(dst).exists():
            problems.append(f"目标已存在，不覆盖：{dst}")
        if str(dst) in targets:
            problems.append(f"两个文件要放到同一个位置：{dst}")
        targets.add(str(dst))
    return problems


def _apply_moves(folder, moves, action):
    """先写整理记录再动文件：中途断了也能凭记录撤销。出错时把已移动的移回去。"""
    folder = Path(folder).resolve()
    problems = _check_moves(moves, folder)
    if problems:
        raise UserError("整理计划有问题，一个文件都没动：\n" + "\n".join(problems))
    record_dir = folder / RECORD_DIR
    record_dir.mkdir(exist_ok=True)
    record = record_dir / f"{now().strftime('%Y%m%d-%H%M%S')}-{action}.json"
    data = {
        "操作": action,
        "时间": now().isoformat(),
        "状态": "进行中",
        "已撤销": False,
        "移动": [{"从": Path(s).resolve().relative_to(folder).as_posix(),
                  "到": Path(d).resolve().relative_to(folder).as_posix()} for s, d in moves],
    }
    atomic_write_json(record, data)
    done = []
    try:
        for src, dst in moves:
            Path(dst).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            done.append((src, dst))
    except Exception:
        for src, dst in reversed(done):
            try:
                shutil.move(str(dst), str(src))
            except OSError:
                pass
        data["状态"] = "失败已回滚"
        data["已撤销"] = True
        atomic_write_json(record, data)
        raise
    data["状态"] = "已完成"
    atomic_write_json(record, data)
    return record


def _rewrite_paths(value, old, new):
    if isinstance(value, dict):
        return {k: _rewrite_paths(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [_rewrite_paths(v, old, new) for v in value]
    if isinstance(value, str) and (value == old or value.startswith(old + "/")):
        return new + value[len(old):]
    return value


def undo(folder, confirm=False):
    folder = Path(folder).expanduser().resolve()
    record_dir = folder / RECORD_DIR
    records = sorted(record_dir.glob("*.json")) if record_dir.is_dir() else []
    records = [r for r in records if not (read_json(r, {}) or {}).get("已撤销")]
    if not records:
        return {"说明": "没有可以撤销的整理记录"}
    record_path = records[-1]
    record = read_json(record_path)
    moves = [(folder / m["到"], folder / m["从"]) for m in reversed(record["移动"])]
    plan_view = {"要撤销": record["操作"], "时间": record["时间"], "移动数": len(moves),
                 "前几项": [f"{m['到']} → {m['从']}" for m in record["移动"][:10]]}
    if not confirm:
        plan_view["说明"] = "这只是预览。用户确认后加 --confirm 执行"
        return plan_view
    # 能从中断处接着撤：已经移回去的跳过；两边都有或都没有的才算问题
    todo, problems = [], []
    for src, dst in moves:
        if not (_inside(folder, src) and _inside(folder, dst)):
            problems.append(f"不在博主文件夹里，不动：{src}")
        elif src.exists() and not dst.exists():
            todo.append((src, dst))
        elif dst.exists() and not src.exists():
            continue
        elif src.exists() and dst.exists():
            problems.append(f"两边都有同名文件，不覆盖：{dst}")
        else:
            problems.append(f"文件找不到了：{src}")
    if problems:
        raise UserError("撤销不了，一个文件都没动：\n" + "\n".join(problems))
    for src, dst in todo:
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
    with editing(folder) as manifest:
        for move in record["移动"]:
            for wid in manifest.works:
                manifest.works[wid] = _rewrite_paths(manifest.works[wid], move["到"], move["从"])
        manifest.log("撤销整理", record["操作"])
    record["已撤销"] = True
    record["撤销时间"] = now().isoformat()
    atomic_write_json(record_path, record)
    _cleanup_empty_dirs(folder, [folder / m["到"] for m in record["移动"]])
    plan_view["结果"] = "已撤销"
    return plan_view


def _cleanup_empty_dirs(folder, paths):
    for path in paths:
        parent = Path(path).parent
        while parent != folder and parent.is_dir():
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent


# ---------------- 按转发量改名 ----------------

def rename_by_forward(folder, confirm=False):
    """把每条作品的文件夹改成 (转发N)月.日-封面标题。数据用清单里最近一次抓取的真实转发量。"""
    folder = Path(folder).expanduser().resolve()
    manifest = Manifest.load(folder)
    moves, rows, missing = [], [], []
    for wid in manifest.sorted_ids("转发"):
        work = manifest.works[wid]
        name = work.get("文件夹")
        if not name or not (folder / name).is_dir():
            continue
        forward = (work.get("数据") or {}).get("转发")
        if forward is None:
            missing.append(work.get("封面标题"))
            continue
        base = _FORWARD_PREFIX.sub("", name)
        new_name = f"(转发{forward}){base}"
        if new_name != name:
            moves.append((folder / name, folder / new_name))
            rows.append({"现在": name, "改成": new_name})
    result = {"要改名": len(moves), "明细": rows[:200], "没有转发数据": missing}
    if not moves:
        result["说明"] = "不需要改名"
        return result
    if not confirm:
        problems = _check_moves(moves)
        result["问题"] = problems
        result["说明"] = "这只是预览。用户确认后加 --confirm 执行；执行后可用 `organize undo` 撤销"
        return result
    record = _apply_moves(folder, moves, "按转发量改名")
    with editing(folder) as manifest:
        for src, dst in moves:
            old, new = src.name, dst.name
            for wid in manifest.works:
                manifest.works[wid] = _rewrite_paths(manifest.works[wid], old, new)
        manifest.log("按转发量改名", f"{len(moves)} 个文件夹，记录 {record.name}")
    result["结果"] = "已改名"
    result["整理记录"] = str(record)
    return result


def strip_forward(folder, confirm=False):
    """把文件夹名里的 (转发N) 去掉，改回 月.日-封面标题。"""
    folder = Path(folder).expanduser().resolve()
    manifest = Manifest.load(folder)
    moves = []
    for work in manifest.works.values():
        name = work.get("文件夹")
        if name and _FORWARD_PREFIX.match(name) and (folder / name).is_dir():
            moves.append((folder / name, folder / _FORWARD_PREFIX.sub("", name)))
    if not confirm:
        return {"要改名": len(moves), "问题": _check_moves(moves), "说明": "这只是预览，确认后加 --confirm"}
    record = _apply_moves(folder, moves, "去掉转发量")
    with editing(folder) as manifest:
        for src, dst in moves:
            for wid in manifest.works:
                manifest.works[wid] = _rewrite_paths(manifest.works[wid], src.name, dst.name)
    return {"已改名": len(moves), "整理记录": str(record)}


# ---------------- 旧素材登记 ----------------

def _old_excel(folder):
    excel_path = folder / EXCEL_NAME
    if not excel_path.is_file():
        return "", [], False
    try:
        from openpyxl import load_workbook
    except ImportError as error:
        raise UserError("读取旧 Excel 需要 openpyxl。经用户同意后运行：python3 -m pip install --user openpyxl") from error
    book = load_workbook(excel_path, read_only=True)
    sheet = book[book.sheetnames[0]]
    rows = list(sheet.iter_rows(values_only=True))
    username = ""
    if "数据说明" in book.sheetnames:
        for row in book["数据说明"].iter_rows(values_only=True):
            if row and row[0] == "账号" and len(row) > 1:
                username = str(row[1] or "")
    legacy_reactions = is_legacy_reaction_book(book)
    book.close()
    if not rows:
        return username, [], legacy_reactions
    headers = [str(h or "") for h in rows[0]]
    return username, [dict(zip(headers, row)) for row in rows[1:] if any(row)], legacy_reactions


def _old_records(folder):
    """读旧版留下的数据。数据以 真实作品数据.json 为准；文件位置以 Excel 为准（旧版回填只改了 Excel）。"""
    excel_user, excel_rows, legacy_reactions = _old_excel(folder)
    by_id = {str(r.get("作品ID")): r for r in excel_rows if r.get("作品ID")}
    data = read_json(folder / "真实作品数据.json")
    if data and isinstance(data.get("记录"), list):
        records = []
        for record in data["记录"]:
            merged = dict(record)
            excel_row = by_id.get(str(record.get("作品ID"))) or {}
            for key in ("本地文件夹", "MP4路径", "文稿路径"):
                if not merged.get(key) and excel_row.get(key):
                    merged[key] = excel_row[key]
            records.append(merged)
        legacy_reactions = {"本批作品数", "表格记录数"} <= data.keys()
        return data.get("账号") or excel_user, data.get("抓取时间") or "", records, "真实作品数据.json + 作品数据总表.xlsx", legacy_reactions
    if excel_rows:
        return excel_user, "", excel_rows, EXCEL_NAME, legacy_reactions
    return "", "", [], "", False


def _clean_title(text):
    """旧表里有的标题被存成了 "[{'shortTitle': 'XX'}]"，取出里面的文字。"""
    match = re.search(r"'shortTitle':\s*'([^']*)'", text or "")
    return match.group(1) if match else text


def _iso_time(text, day):
    """旧数据的时间可能是 '2026-11-09 20:13:00'，统一成带时区的 ISO 格式。"""
    if not text or len(text) < 16:
        return day + "T00:00:00+08:00"
    value = text.replace(" ", "T", 1)
    if not re.search(r"[+-]\d{2}:\d{2}$", value):
        value = value[:19] + "+08:00"
    return value


def _as_text(value):
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def migrate(folder, confirm=False):
    """把旧版生成的素材登记进清单。

    - 每条已在自己文件夹里的（1 号目录那种）：只登记，不移动。
    - 平铺在博主文件夹里的（4 号目录那种）：计划把视频和对应文稿移进各自的文件夹，确认后才移动。
    """
    folder = Path(folder).expanduser().resolve()
    username, captured, records, source, legacy_reactions = _old_records(folder)
    if not records:
        raise UserError("这个文件夹里没有旧版的 真实作品数据.json 或 作品数据总表.xlsx，没法自动登记。可以直接用数据抓取重新建清单")
    moves, registered, unmatched = [], [], []
    plan_works = {}
    for record in records:
        wid = str(record.get("作品ID") or "").strip()
        if not wid or wid == "None":
            continue
        published = _as_text(record.get("发布时间") or record.get("发布日期"))
        if published and len(published) >= 10:
            day = published[:10]
        else:
            unmatched.append({"作品ID": wid, "原因": "没有发布日期"})
            continue
        info = {
            "作品ID": wid,
            "发布时间": _iso_time(_as_text(record.get("发布时间")), day),
            "发布日期": day,
            "封面标题": _clean_title(_as_text(record.get("封面标题"))) or "无标题",
            "封面标题来源": "旧表",
            "视频描述": _as_text(record.get("视频描述")),
            "作品链接": _as_text(record.get("作品链接")),
        }
        counts = {"点赞": int(record.get("点赞数") or 0), "评论": int(record.get("评论数") or 0),
                  "转发": int(record.get("转发量") or 0), "红心": int(record.get("红心数") or 0)}
        if legacy_reactions:
            counts["点赞"], counts["红心"] = counts["红心"], counts["点赞"]
        local_folder = _as_text(record.get("本地文件夹"))
        mp4_text = _as_text(record.get("MP4路径"))
        plan = {"info": info, "counts": counts, "folder": None, "files": {}}
        sub = folder / local_folder if local_folder else None
        if sub and sub.is_dir() and sub.resolve() != folder:
            plan["folder"] = sub.name
            videos = sorted(sub.glob("*.mp4"))
            if videos:
                plan["files"]["MP4"] = f"{sub.name}/{videos[0].name}"
            registered.append({"作品ID": wid, "文件夹": sub.name, "方式": "已在独立文件夹，只登记"})
        else:
            mp4 = Path(mp4_text) if mp4_text else None
            if mp4 and not mp4.is_absolute():
                mp4 = folder / mp4
            if mp4:
                mp4 = mp4.resolve()
            if mp4 and mp4.is_file() and mp4.parent.resolve() == folder:
                new_folder = feeds.folder_name(info)
                plan["folder"] = new_folder
                moves.append((mp4, folder / new_folder / mp4.name))
                plan["files"]["MP4"] = f"{new_folder}/{mp4.name}"
                for separator in ("_", "-"):
                    for suffix, fixed in _LEGACY_SUFFIXES.items():
                        legacy = folder / f"{mp4.stem}{separator}{suffix}"
                        if legacy.is_file():
                            moves.append((legacy, folder / new_folder / fixed))
                registered.append({"作品ID": wid, "文件夹": new_folder, "方式": "平铺文件，移进独立文件夹"})
            else:
                unmatched.append({"作品ID": wid, "封面标题": info["封面标题"], "原因": "找不到对应的视频文件，只登记数据"})
        plan_works[wid] = plan
    problems = _check_moves(moves, folder)
    # 先确认账号对得上，再动文件
    if Manifest.exists(folder) and username:
        existing = (Manifest.load(folder).data.get("账号") or {}).get("username")
        if existing and existing != username:
            problems.append(f"这个文件夹的素材清单属于另一个账号（{existing}），和旧表里的账号（{username}）不一致")
    result = {
        "数据来源": source,
        "作品数": len(plan_works),
        "只登记": sum(1 for r in registered if r["方式"].startswith("已在")),
        "要移动的文件": len(moves),
        "移动明细": [f"{s.name} → {d.parent.name}/{d.name}" for s, d in moves][:60],
        "找不到视频": unmatched,
        "问题": problems,
    }
    if not confirm:
        result["说明"] = "这只是预览，没有动任何文件。用户确认后加 --confirm 执行；移动后可用 `organize undo` 撤销"
        return result
    if problems:
        raise UserError("整理计划有问题，一个文件都没动：\n" + "\n".join(problems))
    record = _apply_moves(folder, moves, "旧素材登记") if moves else None
    with editing(folder, create=True) as manifest:
        if username:
            manifest.bind_account(username)
        for wid, plan in plan_works.items():
            work = manifest.upsert(plan["info"])
            if "数据" not in work:
                manifest.set_counts(wid, plan["counts"], captured or "旧表数据")
            if plan["folder"] and not work.get("文件夹"):
                work["文件夹"] = plan["folder"]
            if plan["files"].get("MP4"):
                work.setdefault("下载", {}).update({"状态": "已完成", "MP4": plan["files"]["MP4"], "验收": "旧素材登记"})
        manifest.refresh_files()
        manifest.log("旧素材登记", f"{len(plan_works)} 条，移动 {len(moves)} 个文件")
    result["结果"] = "已登记"
    if record:
        result["整理记录"] = str(record)
    return result
