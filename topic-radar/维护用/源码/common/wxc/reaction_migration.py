"""离线修正旧素材里对调的点赞和红心，保留原表的其他列和工作表。"""

import shutil
import tempfile
from pathlib import Path

from . import excel
from .manifest import EXCEL_NAME, MANIFEST_NAME, Manifest, current_counts, manifest_lock
from .util import UserError, atomic_write_json

WORKS_SHEETS = ("按转发量", "按发布日期")
# 第一版导出器还没有“来源”标记。用完整表头、固定说明和两张数据表识别它。
LEGACY_HEADERS = [
    "转发排名", "发布日期", "发布时间", "封面标题", "视频描述", "点赞数", "评论数", "转发量", "红心数",
    "本批状态", "作品ID", "作品链接", "本地文件夹", "MP4路径", "文稿路径",
]
LEGACY_NOTE_KEYS = {"抓取时间", "本批视频与文稿", "表格记录数", "新增记录", "路径说明"}


def is_legacy_reaction_book(book):
    """识别带旧字段解释的工具表，手工表和已修正的表都跳过。"""
    if not all(name in book.sheetnames for name in (*WORKS_SHEETS, "数据说明")):
        return False
    notes = {row[0]: str(row[1] or "") for row in book["数据说明"].iter_rows(max_col=2, values_only=True)}
    if notes.get("点赞数") != "平台 likeCount":
        return False
    if notes.get("红心数") not in ("平台 favCount，和点赞数分开", "平台 favCount，与点赞数分列"):
        return False
    if excel.OUR_MARK in notes.get("来源", ""):
        expected = excel.HEADERS
    elif (book.sheetnames == [*WORKS_SHEETS, "数据说明"]
          and LEGACY_NOTE_KEYS <= notes.keys()
          and notes.get("红心数") == "平台 favCount，与点赞数分列"
          and notes.get("转发量") == "平台 forwardCount，文件夹按此值降序排列"):
        expected = LEGACY_HEADERS
    else:
        return False
    return all(list(next(book[name].values, ())) == expected for name in WORKS_SHEETS)


def _swap_workbook(book, path):
    for name in WORKS_SHEETS:
        sheet = book[name]
        headers = [cell.value for cell in sheet[1]]
        likes = headers.index("点赞数") + 1
        hearts = headers.index("红心数") + 1
        for row in range(2, sheet.max_row + 1):
            left, right = sheet.cell(row, likes), sheet.cell(row, hearts)
            if left.data_type == "f" or right.data_type == "f":
                raise UserError(f"{path.name} 的互动列含公式，未改动文件。请先核对这张表")
            left.value, right.value = right.value, left.value
    for label, note in book["数据说明"].iter_rows(max_col=2):
        if label.value in excel.REACTION_NOTES:
            note.value = excel.REACTION_NOTES[label.value]
    book.save(path)


def _prepare(folder, staging=None):
    """扫描符合条件的文件。确认时先在临时目录生成修改后的完整文件。"""
    try:
        from openpyxl import load_workbook
    except ImportError as error:
        raise UserError("修正数据需要 openpyxl，请使用带 Excel 组件的 Python") from error

    paths = []
    unchanged_tables = []
    for name in (EXCEL_NAME, excel.ALT_NAME):
        path = folder / name
        if not path.exists() and not path.is_symlink():
            continue
        if path.is_symlink() or not path.is_file():
            unchanged_tables.append(name)
            continue
        try:
            book = load_workbook(path, read_only=staging is None)
        except Exception:
            unchanged_tables.append(name)
            continue
        try:
            if is_legacy_reaction_book(book):
                paths.append(path)
                if staging:
                    _swap_workbook(book, staging / name)
            else:
                unchanged_tables.append(name)
        finally:
            book.close()

    count = 0
    manifest_path = folder / MANIFEST_NAME
    if manifest_path.is_symlink():
        raise UserError(f"{MANIFEST_NAME} 是链接文件，请指定原始素材目录")
    if manifest_path.is_file():
        manifest = Manifest.load(folder)
        for work in manifest.works.values():
            data = work.get("数据")
            if data:
                corrected = current_counts(data)
                if corrected is not data:
                    work["数据"] = corrected
                    count += 1
        if count:
            paths.append(manifest_path)
            if staging:
                manifest.log("修正点赞和红心", f"修正 {count} 条旧口径数据")
                atomic_write_json(staging / MANIFEST_NAME, manifest.data)
    result = {
        "目录": str(folder),
        "清单需修正作品数": count,
        "需修正文件": [path.name for path in paths],
        "保持原样的表": unchanged_tables,
    }
    return paths, result


def fix_reactions(folder, confirm=False):
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise UserError(f"素材目录不存在：{folder}")
    if not confirm:
        _, result = _prepare(folder)
        result["说明"] = "这是预览。核对文件后加 --confirm，程序会先备份再修正"
        return result

    with manifest_lock(folder), tempfile.TemporaryDirectory(dir=folder, prefix=".互动数据临时-") as directory:
        staging = Path(directory)
        # 核对原文件在生成备份和替换之间没有被另一个工具写过。
        candidates = [folder / name for name in (EXCEL_NAME, excel.ALT_NAME, MANIFEST_NAME)]
        snapshots = {path: path.read_bytes() for path in candidates if not path.is_symlink() and path.is_file()}
        paths, result = _prepare(folder, staging)
        if not paths:
            result["说明"] = "没有需要修正的文件"
            return result
        record_dir = folder / ".整理记录"
        if record_dir.is_symlink():
            raise UserError("整理记录目录是链接，无法将备份安全留在素材目录")
        record_dir.mkdir(exist_ok=True)
        backup = Path(tempfile.mkdtemp(dir=record_dir, prefix="点赞红心修正-"))
        for path in paths:
            if path.is_symlink() or path.read_bytes() != snapshots.get(path):
                raise UserError(f"{path.name} 在预备期间被改动了。请等其他任务结束后重新预览")
            shutil.copy2(path, backup / path.name)
            shutil.copymode(path, staging / path.name)
        published = []
        try:
            for path in paths:
                if path.is_symlink() or path.read_bytes() != snapshots[path]:
                    raise UserError(f"{path.name} 在修正期间被改动了")
                (staging / path.name).replace(path)
                published.append(path)
        except (OSError, UserError) as error:
            failed = []
            for path in reversed(published):
                try:
                    restore = staging / path.name
                    shutil.copy2(backup / path.name, restore)
                    restore.replace(path)
                except OSError:
                    failed.append(path.name)
            if failed:
                raise UserError(f"修正中断，未能还原 {'、'.join(failed)}。原件备份在 {backup}") from error
            raise UserError(f"修正中断，已保留原文件。备份在 {backup}。原因：{error}") from error
    result.update({"说明": "已修正点赞和红心", "备份目录": str(backup)})
    return result
