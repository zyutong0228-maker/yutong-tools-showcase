"""从素材清单或雷达结果生成 Excel。每次完整重建，不做回填。"""

import re
import tempfile
from pathlib import Path

from .manifest import EXCEL_NAME, RADAR_RESULT_NAME, current_counts
from .util import UserError, atomic_write_json, now, read_json

HEADERS = [
    "转发排名", "发布日期", "发布时间", "封面标题", "视频描述", "点赞数", "评论数", "转发量", "红心数",
    "时长(秒)", "下载状态", "画质", "转写状态", "语言", "文稿", "需人工核对", "文件夹", "作品ID", "作品链接", "数据抓取时间",
]
WIDTHS = [9, 12, 19, 32, 60, 9, 9, 9, 9, 9, 12, 12, 12, 9, 22, 22, 36, 22, 40, 19]


def _safe(value):
    text = "" if value is None else str(value)
    # 防止 Excel 把以 = + - @ 开头的描述当公式执行
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def _row(manifest, work, rank):
    data = current_counts(work.get("数据"))
    download = work.get("下载") or {}
    transcript = work.get("转写") or {}
    drafts = []
    if transcript.get("普通话稿"):
        drafts.append("普通话稿")
    if transcript.get("粤语逐字稿"):
        drafts.append("粤语逐字稿")
    published = (work.get("发布时间") or "").replace("T", " ")[:19]
    return {
        "转发排名": rank,
        "发布日期": work.get("发布日期") or "",
        "发布时间": published,
        "封面标题": _safe(work.get("封面标题")),
        "视频描述": _safe(work.get("视频描述")),
        "点赞数": data.get("点赞"),
        "评论数": data.get("评论"),
        "转发量": data.get("转发"),
        "红心数": data.get("红心"),
        "时长(秒)": work.get("时长秒") or download.get("时长秒"),
        "下载状态": download.get("状态") or "未下载",
        "画质": download.get("实际宽高") or download.get("画质") or "",
        "转写状态": transcript.get("文稿状态") or transcript.get("状态") or "未开始",
        "语言": transcript.get("语言") or "",
        "文稿": "、".join(drafts),
        "需人工核对": "是" if transcript.get("人工核对说明") or work.get("封面标题来源") == "待人工核对" else "",
        "文件夹": work.get("文件夹") or "",
        "作品ID": work.get("作品ID"),
        "作品链接": work.get("作品链接") or "",
        "数据抓取时间": (data.get("抓取时间") or "").replace("T", " ")[:19],
    }


ALT_NAME = "作品数据总表-自动生成.xlsx"
OUR_MARK = "本表由“素材清单.json”自动生成"
REACTION_NOTES = {"点赞数": "平台 favCount，微信的大拇指", "红心数": "平台 likeCount，微信的爱心"}


def is_ours(path):
    """这个 Excel 是不是本工具生成的（数据说明表里有我们的标记）。不是的就不能覆盖。"""
    try:
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=True)
        ours = False
        if "数据说明" in book.sheetnames:
            for row in book["数据说明"].iter_rows(values_only=True):
                if row and len(row) > 1 and row[0] == "来源" and OUR_MARK in str(row[1] or ""):
                    ours = True
                    break
        book.close()
        return ours
    except Exception:
        return False


def target_path(manifest):
    """导出到哪：主表是本工具生成的（或不存在）就用主表，否则用另一个名字，不碰用户自己的表。"""
    main = manifest.folder / EXCEL_NAME
    if not main.exists() or is_ours(main):
        return main
    return manifest.folder / ALT_NAME


def managed_exists(manifest):
    path = target_path(manifest)
    return path.exists()


def build(manifest, replace_foreign=False):
    """replace_foreign=True 只给旧素材登记用：先把旧表备份到 .整理记录/，再生成新主表。"""
    main = manifest.folder / EXCEL_NAME
    backup = None
    if replace_foreign and main.exists() and not is_ours(main):
        import shutil

        record_dir = manifest.folder / ".整理记录"
        record_dir.mkdir(exist_ok=True)
        backup = record_dir / f"旧表备份-{now().strftime('%Y%m%d-%H%M%S')}.xlsx"
        shutil.copy2(main, backup)
        output = main
    else:
        output = target_path(manifest)
    result = _build(manifest, output)
    if backup:
        result["旧表已备份到"] = str(backup)
    if output.name == ALT_NAME:
        result["说明"] = f"文件夹里的 {EXCEL_NAME} 不是本工具生成的，没有覆盖它，新表另存为 {ALT_NAME}"
    return result


def _build(manifest, output):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
        from openpyxl.worksheet.table import Table, TableStyleInfo
    except ImportError as error:
        raise UserError("生成 Excel 需要 openpyxl。经用户同意后运行：python3 -m pip install --user openpyxl") from error

    by_forward = manifest.sorted_ids("转发")
    rank = {wid: index for index, wid in enumerate(by_forward, 1)}
    by_date = manifest.sorted_ids("日期")
    workbook = Workbook()
    workbook.remove(workbook.active)
    header_fill = PatternFill("solid", fgColor="2F6B4F")

    def add_sheet(title, ids, table_name):
        sheet = workbook.create_sheet(title)
        sheet.append(HEADERS)
        for wid in ids:
            row = _row(manifest, manifest.works[wid], rank[wid])
            sheet.append([row[h] for h in HEADERS])
            excel_row = sheet.max_row
            folder = row["文件夹"]
            if folder and (manifest.folder / folder).exists():
                cell = sheet.cell(excel_row, HEADERS.index("文件夹") + 1)
                cell.hyperlink = folder
                cell.font = Font(color="0563C1", underline="single")
            link = row["作品链接"]
            if link:
                cell = sheet.cell(excel_row, HEADERS.index("作品链接") + 1)
                cell.hyperlink = link
                cell.font = Font(color="0563C1", underline="single")
        for index, width in enumerate(WIDTHS, 1):
            sheet.column_dimensions[get_column_letter(index)].width = width
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for row_cells in sheet.iter_rows(min_row=2):
            for cell in row_cells:
                if HEADERS[cell.column - 1] in ("封面标题", "视频描述"):
                    cell.alignment = Alignment(vertical="top", wrap_text=True)
        sheet.freeze_panes = "A2"
        if sheet.max_row > 1:
            last = get_column_letter(len(HEADERS))
            table = Table(displayName=table_name, ref=f"A1:{last}{sheet.max_row}")
            table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium4", showRowStripes=True)
            sheet.add_table(table)
        return sheet

    add_sheet("按转发量", by_forward, "WorksByShares")
    add_sheet("按发布日期", by_date, "WorksByDate")
    notes = workbook.create_sheet("数据说明")
    account = manifest.data.get("账号") or {}
    for row in [
        ("项目", "说明"),
        ("账号", f"{account.get('昵称') or ''} {account.get('username') or ''}".strip()),
        ("生成时间", now().strftime("%Y-%m-%d %H:%M:%S")),
        ("作品数", len(by_forward)),
        ("点赞数", REACTION_NOTES["点赞数"]),
        ("评论数", "平台 commentCount"),
        ("转发量", "平台 forwardCount，真实转发次数，和下载顺序无关"),
        ("红心数", REACTION_NOTES["红心数"]),
        ("数据会变", "互动数据是“数据抓取时间”那一刻的数，之后会变化"),
        ("封面标题", "优先用平台短标题，没有时取描述第一句；人工核对过的不会被覆盖"),
        ("文件夹", "点击可打开该作品的文件夹（相对于本表所在位置）"),
        ("来源", OUR_MARK + "，每次会整张重新生成。想手工记东西请另建一个表"),
    ]:
        notes.append(row)
    notes.column_dimensions["A"].width = 14
    notes.column_dimensions["B"].width = 90
    for cell in notes[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
    temp = output.with_name(".tmp-" + output.name)
    workbook.save(temp)
    temp.replace(output)
    return verify(output, len(by_forward))


def verify(path, expected_rows):
    """重新打开 Excel 核对行数和排序，不只看保存成功。"""
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True)
    problems = []
    for name in ["按转发量", "按发布日期"]:
        if name not in book.sheetnames:
            problems.append(f"缺少工作表 {name}")
            continue
        rows = list(book[name].iter_rows(min_row=2, values_only=True))
        if len(rows) != expected_rows:
            problems.append(f"{name} 有 {len(rows)} 行，应为 {expected_rows} 行")
        if name == "按转发量":
            values = [r[HEADERS.index("转发量")] if r[HEADERS.index("转发量")] is not None else -1 for r in rows]
            if values != sorted(values, reverse=True):
                problems.append("按转发量 排序不对")
        else:
            values = [r[HEADERS.index("发布时间")] or "" for r in rows]
            if values != sorted(values, reverse=True):
                problems.append("按发布日期 排序不对")
    book.close()
    return {"Excel": str(path), "行数": expected_rows, "核对通过": not problems, "问题": problems}


# ---------------- 关键词选题雷达 Excel ----------------

RADAR_OUR_MARK = "本表由“关键词选题雷达”自动生成"
RADAR_SORTS = {
    "forward": ("按转发量", "转发排名", "转发", "RadarByShares"),
    "fav": ("按红心数", "红心排名", "红心", "RadarByFavs"),
    "like": ("按点赞数", "点赞排名", "点赞", "RadarByLikes"),
    "comment": ("按评论数", "评论排名", "评论", "RadarByComments"),
    "date": ("按发布日期", "转发排名", "日期", "RadarByDate"),
}
RADAR_WIDTHS = [10, 12, 18, 28, 56, 9, 9, 9, 9, 10, 18, 12, 22, 36, 19]


def radar_headers(rank_label="转发排名"):
    return [
        rank_label, "发布日期", "博主", "封面标题", "视频描述",
        "转发量", "红心数", "点赞数", "评论数", "时长(秒)",
        "搜到它的关键词", "下载状态", "作品ID", "作品链接", "数据抓取时间",
    ]


def radar_sheet_modes(sort_by="forward"):
    if sort_by not in RADAR_SORTS:
        raise UserError("排序只能选：forward（转发）、fav（红心）、like（点赞）、comment（评论）、date（发布日期）")
    if sort_by == "forward":
        return ["forward", "date"]
    if sort_by == "date":
        return ["date", "forward"]
    return [sort_by, "forward", "date"]


def sort_radar_ids(works_map, ids, sort_by="forward"):
    if sort_by not in RADAR_SORTS:
        raise UserError("排序只能选：forward（转发）、fav（红心）、like（点赞）、comment（评论）、date（发布日期）")
    key = RADAR_SORTS[sort_by][2]
    ordered = sorted(ids, key=lambda wid: (works_map[wid].get("发布时间") or "", str(wid)), reverse=True)
    if key != "日期":
        def metric(wid):
            val = current_counts(works_map[wid].get("数据")).get(key)
            return -1 if val is None else val

        ordered = sorted(ordered, key=metric, reverse=True)
    return ordered


def is_radar_ours(path):
    """这个雷达 Excel 是不是本工具生成的。不是的绝不覆盖。"""
    try:
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=True)
        ours = False
        if "数据说明" in book.sheetnames:
            for row in book["数据说明"].iter_rows(values_only=True):
                if row and len(row) > 1 and row[0] == "来源" and RADAR_OUR_MARK in str(row[1] or ""):
                    ours = True
                    break
        book.close()
        return ours
    except Exception:
        return False


def radar_target_path(folder, filename):
    folder = Path(folder)
    raw_path = Path(filename)
    suffix = raw_path.suffix or ".xlsx"
    base_stem = re.sub(r"-自动生成(?:-\d+)?$", "", raw_path.stem)
    preferred = folder / raw_path.name
    if not preferred.is_symlink() and preferred.is_file() and is_radar_ours(preferred):
        return preferred

    family = re.compile(rf"{re.escape(base_stem)}(?:(-自动生成)(?:-(\d+))?)?{re.escape(suffix)}")
    existing = []
    if folder.is_dir():
        for path in folder.iterdir():
            match = family.fullmatch(path.name)
            if match and path != preferred and not path.is_symlink() and path.is_file():
                index = int(match[2] or 1) if match[1] else 0
                existing.append((index, path))
    # 手工表移走后，仍优先刷新已有的生成表。
    for _, path in sorted(existing):
        if is_radar_ours(path):
            return path

    for path in (preferred, folder / f"{base_stem}-自动生成{suffix}"):
        if not path.exists() and not path.is_symlink():
            return path
    index = 2
    while True:
        path = folder / f"{base_stem}-自动生成-{index}{suffix}"
        if not path.exists() and not path.is_symlink():
            return path
        index += 1


def _radar_row(work, rank, rank_label, manifest=None, captured_default=""):
    data = current_counts(work.get("数据"))
    wid = str(work.get("作品ID") or "")
    download_state = "未下载"
    local_folder = ""
    if manifest is not None and wid in manifest.works:
        m_work = manifest.works[wid]
        download_state = (m_work.get("下载") or {}).get("状态") or "未下载"
        local_folder = m_work.get("文件夹") or ""
    keywords = work.get("命中关键词") or []
    captured = (data.get("抓取时间") or captured_default or "").replace("T", " ")[:19]
    return {
        rank_label: rank,
        "发布日期": work.get("发布日期") or "",
        "博主": _safe(work.get("博主")),
        "封面标题": _safe(work.get("封面标题")),
        "视频描述": _safe(work.get("视频描述")),
        "转发量": data.get("转发"),
        "红心数": data.get("红心"),
        "点赞数": data.get("点赞"),
        "评论数": data.get("评论"),
        "时长(秒)": work.get("时长秒"),
        "搜到它的关键词": _safe("、".join(keywords) if isinstance(keywords, list) else keywords),
        "下载状态": download_state,
        "作品ID": wid,
        "作品链接": work.get("作品链接") or "",
        "数据抓取时间": captured,
        "_folder": local_folder,
    }


def build_radar(folder, radar_data, manifest=None, sort_by=None, top=None):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
        from openpyxl.worksheet.table import Table, TableStyleInfo
    except ImportError as error:
        raise UserError("生成 Excel 需要 openpyxl。请先运行 `wxc.py tools setup --only excel`") from error

    folder = Path(folder).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    sort_by = sort_by or radar_data.get("主排序") or "forward"
    modes = radar_sheet_modes(sort_by)
    works_map = radar_data.get("作品") or {}
    all_ids = sort_radar_ids(works_map, list(works_map.keys()), sort_by)
    limit = int(top if (top is not None and int(top) >= 0) else (radar_data.get("截取前N条") or 0))
    selected_ids = all_ids[:limit] if limit > 0 else list(all_ids)

    by_forward = sort_radar_ids(works_map, selected_ids, "forward")
    forward_rank = {wid: index for index, wid in enumerate(by_forward, 1)}

    filename = radar_data.get("Excel文件名") or "选题雷达.xlsx"
    output = radar_target_path(folder, filename)

    workbook = Workbook()
    workbook.remove(workbook.active)
    header_fill = PatternFill("solid", fgColor="2F6B4F")
    captured_default = radar_data.get("抓取时间") or ""

    def add_sheet(mode):
        title, rank_label, _, table_name = RADAR_SORTS[mode]
        headers = radar_headers(rank_label)
        sheet = workbook.create_sheet(title)
        sheet.append(headers)
        ordered = by_forward if mode == "forward" else sort_radar_ids(works_map, selected_ids, mode)
        for index, wid in enumerate(ordered, 1):
            rank = forward_rank[wid] if mode in ("forward", "date") else index
            row = _radar_row(works_map[wid], rank, rank_label, manifest=manifest, captured_default=captured_default)
            sheet.append([row[h] for h in headers])
            excel_row = sheet.max_row
            id_cell = sheet.cell(excel_row, headers.index("作品ID") + 1)
            id_cell.value = str(row["作品ID"])
            id_cell.data_type = "s"
            id_cell.number_format = "@"
            local_folder = row["_folder"]
            if local_folder and (folder / local_folder).exists():
                dl_cell = sheet.cell(excel_row, headers.index("下载状态") + 1)
                dl_cell.hyperlink = local_folder
                dl_cell.font = Font(color="0563C1", underline="single")
            link = row["作品链接"]
            if link:
                link_cell = sheet.cell(excel_row, headers.index("作品链接") + 1)
                link_cell.hyperlink = link
                link_cell.font = Font(color="0563C1", underline="single")
        for index, width in enumerate(RADAR_WIDTHS, 1):
            sheet.column_dimensions[get_column_letter(index)].width = width
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for row_cells in sheet.iter_rows(min_row=2):
            for cell in row_cells:
                if headers[cell.column - 1] in ("封面标题", "视频描述", "搜到它的关键词"):
                    cell.alignment = Alignment(vertical="top", wrap_text=True)
        sheet.freeze_panes = "A2"
        if sheet.max_row > 1:
            last = get_column_letter(len(headers))
            table = Table(displayName=table_name, ref=f"A1:{last}{sheet.max_row}")
            table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium4", showRowStripes=True)
            sheet.add_table(table)

    for mode in modes:
        add_sheet(mode)

    notes = workbook.create_sheet("数据说明")
    keywords_text = "、".join(radar_data.get("搜索关键词") or [])
    total_filtered = len(works_map)
    shown_text = (
        f"筛选后共 {total_filtered} 条，{RADAR_SORTS[sort_by][0]}取前 {len(selected_ids)} 条（各排序表均为同一批 {len(selected_ids)} 条）"
        if limit > 0 and total_filtered > len(selected_ids)
        else str(len(selected_ids))
    )
    note_rows = [
        ("项目", "说明"),
        ("搜索关键词", keywords_text),
        ("数据来源", radar_data.get("来源") or "关键词搜视频"),
        ("日期范围", radar_data.get("范围") or ""),
        ("主排序", RADAR_SORTS[sort_by][0]),
        ("展示条数", shown_text),
        ("生成时间", now().strftime("%Y-%m-%d %H:%M:%S")),
        ("转发量", "平台 forwardCount，真实转发次数"),
        ("红心数", REACTION_NOTES["红心数"]),
        ("点赞数", REACTION_NOTES["点赞数"]),
        ("评论数", "平台 commentCount"),
        ("下载状态", "未挑中下载显示“未下载”；已下载时点击可直接打开作品文件夹"),
        ("数据会变", "互动数据是“数据抓取时间”那一刻的数，之后会变化"),
        ("来源", RADAR_OUR_MARK + "，每次会整张重新生成。想手工记东西请另建一个表"),
    ]
    if (radar_data.get("来源") or "关键词搜视频").startswith("关键词搜视频") and selected_ids:
        missing_links = sum(not works_map[wid].get("作品链接") for wid in selected_ids)
        if missing_links:
            detail = ("关键词搜索结果不提供作品链接" if missing_links == len(selected_ids)
                      else f"本表有 {missing_links} 条关键词搜索结果未提供作品链接")
            note_rows.append(("作品链接", detail))
    if radar_data.get("结果不完整"):
        note_rows.append(("结果不完整", "；".join(radar_data.get("不完整原因") or [])))
    elif radar_data.get("提醒"):
        note_rows.append(("提醒", str(radar_data["提醒"])))
    for row in note_rows:
        notes.append(row)
        if isinstance(row[1], str):
            notes.cell(notes.max_row, 2).data_type = "s"
    notes.column_dimensions["A"].width = 16
    notes.column_dimensions["B"].width = 92
    for cell in notes[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill

    with tempfile.TemporaryDirectory(prefix=".tmp-", dir=folder) as temp_dir:
        temp = Path(temp_dir) / output.name
        workbook.save(temp)
        result = verify_radar(temp, len(selected_ids), modes)
        if not result["核对通过"]:
            raise UserError("雷达表核对失败：" + "、".join(result["问题"]))
        temp.replace(output)
    result["Excel"] = str(output)
    result["主排序"] = RADAR_SORTS[sort_by][0]
    result["展示条数"] = len(selected_ids)
    result["筛选总条数"] = total_filtered
    result["当前表作品ID"] = list(selected_ids)
    if output.name != Path(filename).name:
        result["说明"] = f"文件夹里的 {filename}（及占用名称）不是本工具生成的，没有覆盖它，新表另存为 {output.name}"
    return result


def verify_radar(path, expected_rows, sheet_modes):
    """重新打开雷达 Excel 核对工作表、行数和排序。"""
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True)
    problems = []
    expected_sheets = [RADAR_SORTS[m][0] for m in sheet_modes] + ["数据说明"]
    for name in expected_sheets:
        if name not in book.sheetnames:
            problems.append(f"缺少工作表 {name}")
    metric_col = {"forward": "转发量", "fav": "红心数", "like": "点赞数", "comment": "评论数"}
    for mode in sheet_modes:
        name, rank_label, _, _ = RADAR_SORTS[mode]
        if name not in book.sheetnames:
            continue
        headers = radar_headers(rank_label)
        rows = list(book[name].iter_rows(min_row=2, values_only=True))
        if len(rows) != expected_rows:
            problems.append(f"{name} 有 {len(rows)} 行，应为 {expected_rows} 行")
        if mode == "date":
            dates = [str(r[headers.index("发布日期")] or "") for r in rows]
            if dates != sorted(dates, reverse=True):
                problems.append(f"{name} 排序不对")
        else:
            col_idx = headers.index(metric_col[mode])
            values = [r[col_idx] if r[col_idx] is not None else -1 for r in rows]
            if values != sorted(values, reverse=True):
                problems.append(f"{name} 排序不对")
    book.close()
    return {"Excel": str(path), "行数": expected_rows, "工作表": expected_sheets, "核对通过": not problems, "问题": problems}


def radar_pick_matches(path, sort_by, expected_ids):
    """核对磁盘上的主表及逐行作品 ID，防止表和雷达 JSON 更新了一半。"""
    try:
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=True)
        try:
            sheet = book.worksheets[0]
            title, rank_label, _, _ = RADAR_SORTS[sort_by]
            column = radar_headers(rank_label).index("作品ID") + 1
            if sheet.title != title or sheet.cell(1, column).value != "作品ID":
                return False
            actual_ids = [
                str(wid) for (wid,) in sheet.iter_rows(
                    min_row=2, min_col=column, max_col=column, values_only=True,
                )
            ]
            return actual_ids == expected_ids
        finally:
            book.close()
    except Exception:
        return False


def build_radar_from_folder(folder, manifest=None, sort_by=None, top=None, only_if_managed=False):
    folder = Path(folder).expanduser().resolve()
    radar_path = folder / RADAR_RESULT_NAME
    radar_data = read_json(radar_path)
    if radar_data is None:
        if only_if_managed:
            return None
        raise UserError(f"{folder} 里还没有 {RADAR_RESULT_NAME}")
    filename = radar_data.get("Excel文件名") or "选题雷达.xlsx"
    target = radar_target_path(folder, filename)
    if only_if_managed and not target.is_file():
        return None
    actual_sort = sort_by or radar_data.get("主排序") or "forward"
    prev_top = int(radar_data.get("截取前N条") or 0)
    actual_top = prev_top if (top is None or int(top) < 0) else int(top)
    res = build_radar(folder, radar_data, manifest=manifest, sort_by=actual_sort, top=actual_top)
    actual_filename = Path(res["Excel"]).name
    if (
        radar_data.get("主排序") != actual_sort
        or prev_top != actual_top
        or radar_data.get("当前表作品ID") != res["当前表作品ID"]
        or radar_data.get("Excel文件名") != actual_filename
    ):
        radar_data["主排序"] = actual_sort
        radar_data["截取前N条"] = actual_top
        radar_data["当前表作品ID"] = res["当前表作品ID"]
        radar_data["Excel文件名"] = actual_filename
        atomic_write_json(radar_path, radar_data)
    return res
