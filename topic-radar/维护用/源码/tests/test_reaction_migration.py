"""用合成文件验证旧互动口径修正，全程离线。"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

COMMON = Path(__file__).resolve().parent.parent / "common"
sys.path.insert(0, str(COMMON))

from wxc import excel, reaction_migration as migration
from wxc.manifest import EXCEL_NAME, MANIFEST_NAME, Manifest, current_counts
from wxc.util import UserError


@unittest.skipUnless(importlib.util.find_spec("openpyxl"), "需要 openpyxl")
class ReactionMigrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.manifest = self.folder / MANIFEST_NAME
        self.main = self.folder / EXCEL_NAME
        self.alternate = self.folder / excel.ALT_NAME

    def make_table(self, path, old_v1=False, user_owned=False):
        from openpyxl import Workbook

        book = Workbook()
        book.remove(book.active)
        headers = migration.LEGACY_HEADERS if old_v1 else excel.HEADERS
        for name in migration.WORKS_SHEETS:
            sheet = book.create_sheet(name)
            sheet.append(headers)
            for wid, wrong_likes, wrong_hearts in (("1", 1128, 1070), ("2", 164, 362), ("3", None, 0)):
                values = {"作品ID": wid, "点赞数": wrong_likes, "红心数": wrong_hearts, "封面标题": "保留标题"}
                sheet.append([values.get(column) for column in headers])
        notes = book.create_sheet("数据说明")
        notes.append(("点赞数", "平台 likeCount"))
        notes.append(("红心数", "平台 favCount，与点赞数分列" if old_v1 else "平台 favCount，和点赞数分开"))
        if old_v1:
            for label in migration.LEGACY_NOTE_KEYS:
                notes.append((label, "说明"))
            notes.append(("转发量", "平台 forwardCount，文件夹按此值降序排列"))
        elif not user_owned:
            notes.append(("来源", excel.OUR_MARK))
        book.save(path)
        book.close()

    def make_manifest(self):
        records = {
            "1": {"作品ID": "1", "数据": {"点赞": 1128, "红心": 1070, "抓取时间": "原时间"}},
            "2": {"作品ID": "2", "数据": {"点赞": 164, "红心": 362}},
            "3": {"作品ID": "3", "数据": {"点赞": None, "红心": 0}},
            "4": {"作品ID": "4", "下载": {"状态": "完成"}},
        }
        manifest = Manifest(self.folder, {"版本": 1, "作品": records, "记录": []})
        manifest.set_counts("4", {"点赞": 3, "红心": 5, "转发": 1}, "新时间")
        manifest.save()

    def assert_corrected_table(self, path):
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=True)
        try:
            for name in migration.WORKS_SHEETS:
                headers, *rows = book[name].values
                records = [dict(zip(headers, row)) for row in rows]
                self.assertEqual([(r["点赞数"], r["红心数"]) for r in records], [(1070, 1128), (362, 164), (0, None)])
                self.assertTrue(all(r["封面标题"] == "保留标题" for r in records))
            notes = dict(book["数据说明"].values)
            self.assertIn("favCount", notes["点赞数"])
            self.assertIn("likeCount", notes["红心数"])
        finally:
            book.close()

    def run_cli(self, *flags):
        completed = subprocess.run(
            [sys.executable, str(COMMON / "wxc.py"), "organize", "fix-reactions", "--folder", str(self.folder), *flags],
            check=True, capture_output=True, text=True,
        )
        return json.loads(completed.stdout)

    def test_cli_preview_confirm_backup_and_second_run(self):
        self.make_manifest()
        self.make_table(self.main, user_owned=True)
        self.make_table(self.alternate)
        before = {p: p.read_bytes() for p in (self.main, self.alternate, self.manifest)}
        preview = self.run_cli()
        self.assertEqual(preview["清单需修正作品数"], 3)
        self.assertEqual(preview["需修正文件"], [excel.ALT_NAME, MANIFEST_NAME])
        self.assertEqual(preview["保持原样的表"], [EXCEL_NAME])
        self.assertFalse((self.folder / ".整理记录").exists())
        self.assertEqual({p: p.read_bytes() for p in before}, before)

        applied = self.run_cli("--confirm")
        backup = Path(applied["备份目录"])
        for path in (self.alternate, self.manifest):
            self.assertEqual((backup / path.name).read_bytes(), before[path])
        self.assertEqual(self.main.read_bytes(), before[self.main])
        self.assert_corrected_table(self.alternate)
        works = Manifest.load(self.folder).works
        self.assertEqual([(w["数据"]["点赞"], w["数据"]["红心"]) for w in works.values()],
                         [(1070, 1128), (362, 164), (0, None), (3, 5)])
        self.assertEqual(works["1"]["数据"]["抓取时间"], "原时间")
        self.assertEqual(works["4"]["下载"], {"状态": "完成"})

        after = {p: p.read_bytes() for p in before}
        self.assertEqual(self.run_cli("--confirm")["需修正文件"], [])
        self.assertEqual({p: p.read_bytes() for p in after}, after)

    def test_v1_generated_workbook_without_a_manifest(self):
        self.make_table(self.main, old_v1=True)
        self.assertEqual(self.run_cli()["需修正文件"], [EXCEL_NAME])
        self.run_cli("--confirm")
        self.assertFalse(self.manifest.exists())
        self.assert_corrected_table(self.main)

    def test_interrupted_replacement_restores_originals(self):
        self.make_manifest()
        self.make_table(self.main)
        before = {p: p.read_bytes() for p in (self.main, self.manifest)}
        replace = Path.replace

        def fail_manifest(source, target):
            if target == self.manifest:
                raise OSError("模拟最后一个文件写入失败")
            return replace(source, target)

        with mock.patch.object(Path, "replace", fail_manifest):
            with self.assertRaisesRegex(UserError, "已保留原文件"):
                migration.fix_reactions(self.folder, confirm=True)
        self.assertEqual({p: p.read_bytes() for p in before}, before)

    def test_reading_a_legacy_count_does_not_modify_its_source(self):
        old = {"点赞": 1128, "红心": 1070}
        corrected = current_counts(old)
        self.assertEqual((corrected["点赞"], corrected["红心"]), (1070, 1128))
        self.assertEqual(old, {"点赞": 1128, "红心": 1070})
        self.assertIs(current_counts(corrected), corrected)

def setUpModule():
    import no_gui_guard
    no_gui_guard.install()


def tearDownModule():
    import no_gui_guard
    no_gui_guard.uninstall()
