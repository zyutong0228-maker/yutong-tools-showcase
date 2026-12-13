"""C3 智能更新离线测试：全部使用临时启动包和模拟下载，不连微信、不改上网设置。"""

import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

HELPER = Path(__file__).resolve().parents[1] / "helper"
sys.path.insert(0, str(HELPER))
COMPANY = "https://company-mac.local:8765"


def setUpModule():
    import no_gui_guard
    no_gui_guard.install()
    global updater, workbench
    import updater
    import workbench

def tearDownModule():
    import no_gui_guard
    no_gui_guard.uninstall()


def file_entry(path, data, *, platform="mac-arm64", full=False):
    return {
        "path": path,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "version": "test",
        "mode": 0o644,
        "type": "file",
        "requires_full_package": full,
    }


def make_manifest(files, version, platform="mac-arm64"):
    return {
        "format": 1,
        "package_version": version,
        "platform": platform,
        "files": [file_entry(path, data, platform=platform, full=(platform == "windows" and path.startswith("runtime/python/")))
                  for path, data in sorted(files.items())],
    }


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="wxc-update-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "启动包"
        self.root.mkdir()
        self.local_files = {
            "维护用/源码/helper/a.py": b"old-a",
            "维护用/源码/helper/b.py": b"same-b",
            "维护用/源码/helper/remove.py": b"remove-me",
        }
        for rel, data in self.local_files.items():
            path = self.root / Path(*rel.split("/"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.local = make_manifest(self.local_files, "C3-TEST-1")
        (self.root / updater.MANIFEST_PATH).parent.mkdir(parents=True, exist_ok=True)
        (self.root / updater.MANIFEST_PATH).write_bytes(updater.manifest_bytes(self.local))

    def remote(self, files, version="C3-TEST-2", platform="mac-arm64"):
        return make_manifest(files, version, platform)

    def fetcher(self, files, calls, *, corrupt=None, fail=False):
        def fetch(url, destination, _size, *, cancel=None, on_chunk=None):
            del cancel
            rel = parse_qs(urlsplit(url).query)["path"][0]
            calls.append(rel)
            data = files[rel]
            if corrupt == rel:
                data = bytes([data[0] ^ 1]) + data[1:]
            if fail:
                Path(destination).write_bytes(data[:1])
                raise updater.UpdateError("offline", "连上公司 WiFi 再更新")
            Path(destination).write_bytes(data)
            if on_chunk:
                on_chunk(len(data))
        return fetch

    def test_only_changed_file_is_downloaded_and_installed(self):
        remote_files = {**self.local_files, "维护用/源码/helper/a.py": b"new-a"}
        remote = self.remote(remote_files)
        calls = []
        with mock.patch.object(updater, "_hash_file", wraps=updater._hash_file) as hash_file:
            plan = updater.prepare_update(self.root, remote, COMPANY, file_fetcher=self.fetcher(remote_files, calls))
            result = updater.apply_pending(self.root)
        self.assertEqual(calls, ["维护用/源码/helper/a.py"])
        self.assertEqual(plan["downloadCount"], 1)
        self.assertEqual(plan["downloadBytes"], len(b"new-a"))
        self.assertTrue(result["applied"])
        self.assertEqual((self.root / "维护用/源码/helper/a.py").read_bytes(), b"new-a")
        self.assertEqual((self.root / "维护用/源码/helper/b.py").read_bytes(), b"same-b")
        hashed_paths = {Path(call.args[0]).name for call in hash_file.call_args_list}
        self.assertNotIn("b.py", hashed_paths)
        backup = self.root / updater.UPDATE_DIR / updater.BACKUP_DIR / "files/维护用/源码/helper/a.py"
        self.assertEqual(backup.read_bytes(), b"old-a")
        self.assertEqual(updater.read_manifest(self.root / updater.MANIFEST_PATH)["package_version"], "C3-TEST-2")

    def test_new_tool_downloads_only_the_new_file(self):
        new_path = "runtime/bin/new-tool"
        remote_files = {**self.local_files, new_path: b"new-tool-contents"}
        calls = []
        updater.prepare_update(self.root, self.remote(remote_files), COMPANY,
                               file_fetcher=self.fetcher(remote_files, calls))
        updater.apply_pending(self.root)
        self.assertEqual(calls, [new_path])
        self.assertEqual((self.root / "runtime/bin/new-tool").read_bytes(), b"new-tool-contents")

    def test_checksum_mismatch_and_interrupted_download_keep_old_version(self):
        remote_files = {**self.local_files, "维护用/源码/helper/a.py": b"new-a"}
        remote = self.remote(remote_files)
        for options in ({"corrupt": "维护用/源码/helper/a.py"}, {"fail": True}):
            with self.subTest(options=options):
                calls = []
                with self.assertRaises(updater.UpdateError):
                    updater.prepare_update(self.root, remote, COMPANY,
                                           file_fetcher=self.fetcher(remote_files, calls, **options))
                self.assertEqual((self.root / "维护用/源码/helper/a.py").read_bytes(), b"old-a")
                self.assertEqual(updater.read_manifest(self.root / updater.MANIFEST_PATH)["package_version"], "C3-TEST-1")
                self.assertFalse((self.root / updater.UPDATE_DIR / updater.STAGING_DIR).exists())
                self.assertFalse(updater.apply_pending(self.root)["applied"])

    def test_replaced_and_deleted_files_are_backed_up_and_user_file_is_untouched(self):
        user_file = self.root / "同事自己的说明.txt"
        user_file.write_text("不要动", encoding="utf-8")
        remote_files = {key: value for key, value in self.local_files.items() if key != "维护用/源码/helper/remove.py"}
        remote_files["维护用/源码/helper/a.py"] = b"new-a"
        updater.prepare_update(self.root, self.remote(remote_files), COMPANY,
                               file_fetcher=self.fetcher(remote_files, []))
        updater.apply_pending(self.root)
        backup_files = self.root / updater.UPDATE_DIR / updater.BACKUP_DIR / "files"
        self.assertEqual((backup_files / "维护用/源码/helper/a.py").read_bytes(), b"old-a")
        self.assertEqual((backup_files / "维护用/源码/helper/remove.py").read_bytes(), b"remove-me")
        self.assertFalse((self.root / "维护用/源码/helper/remove.py").exists())
        self.assertEqual(user_file.read_text(encoding="utf-8"), "不要动")

        second_files = {**remote_files, "维护用/源码/helper/a.py": b"third-a"}
        updater.prepare_update(self.root, self.remote(second_files, "C3-TEST-3"), COMPANY,
                               file_fetcher=self.fetcher(second_files, []))
        updater.apply_pending(self.root)
        self.assertEqual((backup_files / "维护用/源码/helper/a.py").read_bytes(), b"new-a")
        self.assertFalse((backup_files / "维护用/源码/helper/remove.py").exists())
        self.assertEqual(user_file.read_text(encoding="utf-8"), "不要动")

    def test_interrupted_apply_recovers_old_files_on_next_startup(self):
        remote_files = {**self.local_files, "维护用/源码/helper/a.py": b"new-a"}
        updater.prepare_update(self.root, self.remote(remote_files), COMPANY,
                               file_fetcher=self.fetcher(remote_files, []))
        with mock.patch.object(updater.os, "chmod", side_effect=OSError("模拟断电")):
            with self.assertRaises(OSError):
                updater._apply_ready(self.root)
        self.assertTrue((self.root / updater.UPDATE_DIR / updater.JOURNAL_FILE).is_file())
        result = updater.apply_pending(self.root)
        self.assertTrue(result["recovered"])
        self.assertEqual((self.root / "维护用/源码/helper/a.py").read_bytes(), b"old-a")
        self.assertEqual(updater.read_manifest(self.root / updater.MANIFEST_PATH)["package_version"], "C3-TEST-1")
        self.assertEqual(updater.read_status(self.root)["code"], "interrupted")

    def test_manual_restore_returns_to_the_previous_version(self):
        added = "runtime/bin/added-tool"
        remote_files = {key: value for key, value in self.local_files.items() if key != "维护用/源码/helper/remove.py"}
        remote_files.update({"维护用/源码/helper/a.py": b"new-a", added: b"added"})
        updater.prepare_update(self.root, self.remote(remote_files), COMPANY,
                               file_fetcher=self.fetcher(remote_files, []))
        updater.apply_pending(self.root)
        result = updater.restore_latest_backup(self.root)
        self.assertTrue(result["recovered"])
        self.assertEqual((self.root / "维护用/源码/helper/a.py").read_bytes(), b"old-a")
        self.assertEqual((self.root / "维护用/源码/helper/remove.py").read_bytes(), b"remove-me")
        self.assertFalse((self.root / added).exists())
        self.assertEqual(updater.read_manifest(self.root / updater.MANIFEST_PATH)["package_version"], "C3-TEST-1")

    def test_manual_restore_keeps_user_file_at_previously_removed_path(self):
        removed = "维护用/源码/helper/remove.py"
        remote_files = {path: data for path, data in self.local_files.items() if path != removed}
        updater.prepare_update(self.root, self.remote(remote_files), COMPANY,
                               file_fetcher=self.fetcher(remote_files, []))
        updater.apply_pending(self.root)
        new_file = self.root / removed
        new_file.write_bytes(b"created-after-update")
        with self.assertRaises(updater.UpdateError) as caught:
            updater.restore_latest_backup(self.root)
        self.assertEqual(caught.exception.code, "local_changed")
        self.assertEqual(new_file.read_bytes(), b"created-after-update")
        self.assertEqual(updater.read_manifest(self.root / updater.MANIFEST_PATH)["package_version"], "C3-TEST-2")

    def test_modified_or_foreign_target_is_never_overwritten(self):
        new_path = "runtime/bin/colleague-tool"
        (self.root / "runtime/bin").mkdir(parents=True)
        (self.root / new_path).write_bytes(b"colleague-file")
        remote_files = {**self.local_files, new_path: b"remote-file"}
        updater.prepare_update(self.root, self.remote(remote_files), COMPANY,
                               file_fetcher=self.fetcher(remote_files, []))
        with self.assertRaises(updater.UpdateError) as caught:
            updater.apply_pending(self.root)
        self.assertEqual(caught.exception.code, "local_changed")
        self.assertEqual((self.root / new_path).read_bytes(), b"colleague-file")

    def test_windows_running_python_requires_full_package(self):
        remote_files = {**self.local_files, "runtime/python/python.exe": b"new-python"}
        local = make_manifest({**self.local_files, "runtime/python/python.exe": b"old-python"}, "C3-TEST-1", "windows")
        remote = make_manifest(remote_files, "C3-TEST-2", "windows")
        plan = updater.plan_update(local, remote)
        self.assertTrue(plan["requiresFullPackage"])
        (self.root / updater.MANIFEST_PATH).write_bytes(updater.manifest_bytes(local))
        (self.root / "runtime/python").mkdir(parents=True)
        (self.root / "runtime/python/python.exe").write_bytes(b"old-python")
        with self.assertRaises(updater.UpdateError) as caught:
            updater.prepare_update(self.root, remote, COMPANY, file_fetcher=self.fetcher(remote_files, []))
        self.assertEqual(caught.exception.code, "full_package")

    def test_default_fetcher_reads_realistically_sized_manifest(self):
        files = {f"runtime/python/lib/file{i}.py": b"x" for i in range(100)}
        remote = make_manifest(files, "C3-TEST-2")
        raw = updater.manifest_bytes(remote)
        self.assertGreater(len(raw), 8192)
        with mock.patch.object(updater, "open_update_url", return_value=io.BytesIO(raw)) as opened:
            result = workbench._default_version_fetcher(COMPANY + "/api/update/manifest?platform=mac-arm64")
        self.assertEqual(updater.validate_manifest(result), updater.validate_manifest(remote))
        self.assertEqual(opened.call_args.args[0].full_url.split("?", 1)[0], COMPANY + "/api/update/manifest")

    def test_plain_http_company_site_still_updates_changed_files_only(self):
        base_url = COMPANY.replace("https:", "http:")
        remote_files = {**self.local_files, "维护用/源码/helper/a.py": b"new-a"}
        remote = self.remote(remote_files)
        urls = []

        def fetch(url):
            urls.append(url)
            if url.endswith("/api/version"):
                return {"package_version": "C3-TEST-2", "download_url": base_url}
            return remote

        with tempfile.TemporaryDirectory() as state_dir:
            app = workbench.Workbench(state_dir, package_version="C3-TEST-1", package_root=self.root,
                                      asset_base_url=base_url, version_fetcher=fetch, async_version_check=False,
                                      update_file_fetcher=self.fetcher(remote_files, []))
            info = app.version_info()
            self.assertTrue(info["hasUpdate"])
            self.assertTrue(info["updateSupported"])
            self.assertFalse(info["requiresFullPackage"])
            self.assertTrue(info["canUpdate"])
            self.assertEqual(info["downloadCount"], 1)
            self.assertTrue(urls[1].startswith(base_url + "/api/update/manifest?"))
            app.close()

    def test_update_fetch_stays_on_the_company_address(self):
        for base in (COMPANY, COMPANY.replace("https:", "http:")):
            request = updater.urllib.request.Request(base + "/api/update/manifest")
            redirect = updater._UpdateRedirect()
            other_scheme = base.replace("https:", "http:") if base.startswith("https:") else base.replace("http:", "https:")
            for destination in (other_scheme, "https://invalid.example", base.rsplit(":", 1)[0] + ":8767"):
                with self.subTest(base=base, destination=destination), self.assertRaises(updater.UpdateError):
                    redirect.redirect_request(request, None, 302, "", {}, destination + "/manifest")
            allowed = redirect.redirect_request(request, None, 302, "", {}, base + "/manifest")
            self.assertEqual(allowed.full_url, base + "/manifest")
        self.assertFalse(updater.trusted_update_url("ftp://company-mac.local/x"))
        self.assertFalse(updater.trusted_update_url("http://user:pw@company-mac.local:8765/x"))

    def test_busy_task_refuses_update_and_version_check_hashes_nothing(self):
        remote_files = {**self.local_files, "维护用/源码/helper/a.py": b"new-a"}
        remote = self.remote(remote_files)

        def fetch(url):
            if url.endswith("/api/version"):
                return {"package_version": "C3-TEST-2", "download_url": COMPANY}
            return remote

        with tempfile.TemporaryDirectory() as state_dir:
            app = workbench.Workbench(
                state_dir, package_version="C3-TEST-1", package_root=self.root,
                asset_base_url=COMPANY, version_fetcher=fetch, async_version_check=False,
                update_file_fetcher=self.fetcher(remote_files, []),
            )
            active = workbench.Search("me", ())
            app.jobs[active.id] = active
            with mock.patch.object(updater, "_hash_file", side_effect=AssertionError("不该重算全部文件")):
                info = app.version_info()
                self.assertTrue(info["hasUpdate"])
                self.assertTrue(info["busy"])
                self.assertFalse(info["canUpdate"])
                with self.assertRaises(workbench.RequestError) as caught:
                    app.start_update("me", {"agreed": True, "version": "C3-TEST-2"})
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(str(caught.exception), "等当前任务做完再更新")
            active.done.set()
            job = app.start_update("me", {"agreed": True, "version": "C3-TEST-2"})
            self.assertTrue(job["id"])
            self.assertTrue(app.update_job.done.wait(3))
            self.assertTrue(app.update_job.ready)
            self.assertTrue(app.mark_update_restart())
            app.close()

    def test_mac_launcher_applies_after_exit_code_and_starts_new_helper(self):
        if sys.platform != "darwin":
            self.skipTest("Mac 启动脚本专项测试")
        launcher = Path(__file__).resolve().parents[3] / "启动工作台助手.command"
        updater_source = HELPER / "updater.py"
        helper = self.root / "维护用/源码/helper"
        helper.mkdir(parents=True, exist_ok=True)
        old_server = b'''from pathlib import Path\nimport sys\nimport updater\nroot = Path(__file__).resolve().parents[3]\nremote = updater.read_manifest(root / "remote.json")\nnew_data = (root / "new-server.txt").read_bytes()\ndef fetch(_url, destination, _size, **_kwargs):\n    destination.write_bytes(new_data)\nupdater.prepare_update(root, remote, "http://company", file_fetcher=fetch)\nsys.exit(42)\n'''
        new_server = b'print("new-helper-started", flush=True)\n'
        (helper / "server.py").write_bytes(old_server)
        (helper / "updater.py").write_bytes(updater_source.read_bytes())
        (self.root / "启动工作台助手.command").write_bytes(launcher.read_bytes())
        (self.root / "new-server.txt").write_bytes(new_server)
        packaged = {
            "维护用/源码/helper/server.py": old_server,
            "维护用/源码/helper/updater.py": updater_source.read_bytes(),
            "启动工作台助手.command": launcher.read_bytes(),
        }
        local = make_manifest(packaged, "C3-TEST-1")
        remote = make_manifest({**packaged, "维护用/源码/helper/server.py": new_server}, "C3-TEST-2")
        (self.root / updater.MANIFEST_PATH).write_bytes(updater.manifest_bytes(local))
        (self.root / "remote.json").write_bytes(updater.manifest_bytes(remote))
        result = subprocess.run(
            ["bash", str(self.root / "启动工作台助手.command")], cwd=self.root,
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("new-helper-started", result.stdout)
        self.assertEqual((helper / "server.py").read_bytes(), new_server)
        self.assertEqual(updater.read_manifest(self.root / updater.MANIFEST_PATH)["package_version"], "C3-TEST-2")
        self.assertEqual((self.root / "new-server.txt").read_bytes(), new_server)

    def test_frontend_busy_state_and_restart_refresh(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("需要 node 执行网页测试")
        page = Path(__file__).resolve().parents[3] / "工作台原型/视频号选题工作台-原型.html"
        harness = r"""
const assert = require("node:assert/strict");
const html = require("node:fs").readFileSync(process.argv[1], "utf8");
const start = html.indexOf("  let versionCheckTimer = null;");
const end = html.indexOf("  function enterLiveWorkbench", start);
assert.ok(start >= 0 && end > start);
const elements = new Map();
const element = id => {
  if (!elements.has(id)) {
    const classes = new Set(id === "update-modal" ? ["modal-backdrop"] : []);
    elements.set(id, {
      id, hidden: false, disabled: false, textContent: "", href: "", style: {},
      classList: {add: name => classes.add(name), remove: name => classes.delete(name),
        contains: name => classes.has(name)}, addEventListener() {},
    });
  }
  return elements.get(id);
};
const requests = [];
let readyCalls = 0;
let reloaded = false;
let failDownload = true;
const backdropStart = html.indexOf("    const modalBackdrop =");
const clickBackdrop = new Function("e", html.slice(backdropStart, html.indexOf("\n  });", backdropStart)));
const updateModal = element("update-modal");
const info = {
  currentVersion: "C3-TEST-1", currentDisplayVersion: "V1.1.0", currentReleaseNotes: ["当前版说明"],
  latestVersion: "C3-TEST-2", latestDisplayVersion: "V1.2.0", latestReleaseNotes: ["第一条新说明", "第二条新说明"], hasUpdate: true,
  updateSupported: true, canUpdate: true, busy: false, requiresFullPackage: false,
  downloadUrl: "http://company-mac.local:8765", downloadBytes: 5, downloadCount: 1,
};
const helperRequest = async (path, options = {}) => {
  requests.push(path);
  if (path === "update/start") return {id: "update-1", ready: false};
  if (path === "update/progress") {
    clickBackdrop({target: updateModal});
    if (!updateModal.classList.contains("open")) throw new Error("下载时误关弹窗");
    if (failDownload) return {error: "下载中断，请联网重试", errorCode: "download_failed"};
    return {id: "update-1", ready: true, restartRequired: true, percent: 100};
  }
  if (path === "ready") {
    clickBackdrop({target: updateModal});
    assert.ok(updateModal.classList.contains("open"), "重启时应保留弹窗");
    readyCalls += 1;
    if (readyCalls === 1) throw new Error("down");
    return {running: true};
  }
  if (path === "version-check") return {...info, currentVersion: "C3-TEST-2"};
  throw new Error(path);
};
const flow = new Function("$", "helperRequest", "setTimeout", "clearTimeout", "showToast", "delay", "window", "location", "escapeXml",
  html.slice(start, end) + "return {updateVersionBanner, openSmartUpdate, openCurrentRelease, startSmartUpdate};")(
    element, helperRequest, () => 1, () => {}, () => {}, async () => {}, {open() {}},
    {reload() { reloaded = true; }}, String,
  );
(async () => {
  flow.updateVersionBanner({...info, busy: true, canUpdate: false});
  assert.equal(element("update-now-btn").disabled, true);
  assert.equal(element("update-now-btn").textContent, "等当前任务做完再更新");
  flow.updateVersionBanner(info);
  assert.equal(element("update-banner-link").textContent, "有新版本 V1.2.0");
  await flow.openCurrentRelease();
  assert.equal(element("current-release-title").textContent, "当前版本 V1.1.0");
  assert.match(element("current-release-notes").innerHTML, /当前版说明/);
  await flow.openSmartUpdate();
  assert.equal(element("update-version-text").textContent, "有新版本 V1.2.0");
  assert.match(element("update-release-notes").innerHTML, /第一条新说明/);
  assert.match(element("update-release-notes").innerHTML, /第二条新说明/);
  clickBackdrop({target: updateModal});
  assert.ok(!updateModal.classList.contains("open"));
  await flow.openSmartUpdate();
  await flow.startSmartUpdate();
  assert.equal(element("update-error-text").textContent, "下载中断，请联网重试");
  assert.equal(element("close-update-btn").hidden, false);
  clickBackdrop({target: updateModal});
  assert.ok(!updateModal.classList.contains("open"));
  failDownload = false;
  await flow.openSmartUpdate();
  await flow.startSmartUpdate();
  assert.equal(reloaded, true);
  assert.ok(requests.includes("update/start"));
  assert.ok(requests.includes("update/progress"));
  assert.ok(readyCalls >= 2);
  console.log("update-ui-ok");
})().catch(error => { console.error(error); process.exit(1); });
"""
        result = subprocess.run([node, "-e", harness, str(page)], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("update-ui-ok", result.stdout)


class ReleaseVersionTests(unittest.TestCase):
    @staticmethod
    def _site():
        spec = importlib.util.spec_from_file_location("wxc_site_release", HELPER / "site.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_latest_release_is_single_source_and_packaged_with_display_version(self):
        import settings
        site = self._site()

        root = Path(__file__).resolve().parents[3]
        release = settings.latest_release(root)
        config = settings.load_config()
        self.assertEqual(release["version"], "V1.3.0")
        self.assertEqual(config["display_version"], release["version"])
        self.assertGreaterEqual(len(release["notes"]), 4)

        with tempfile.TemporaryDirectory() as cache:
            data = site.package(config, "mac-arm64", cache_dir=cache)
        import zipfile
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            top = "视频号选题工作台助手-mac-arm64"
            packaged_notes = archive.read(f"{top}/更新说明.md").decode("utf-8")
            packaged_config = json.loads(archive.read(f"{top}/维护用/源码/helper/config.json"))
        self.assertIn("## V1.3.0", packaged_notes)
        self.assertEqual(packaged_config["display_version"], "V1.3.0")

    def test_remote_display_notes_and_old_site_fallback_keep_internal_update_check(self):
        with tempfile.TemporaryDirectory() as temp:
            common = dict(
                package_version="C3-TEST-1", display_version="V1.1.0",
                package_root=Path(temp), asset_base_url=COMPANY,
                release_notes_root=temp, async_version_check=False,
            )
            old_app = workbench.Workbench(
                Path(temp) / "old-state",
                version_fetcher=lambda _url: {"package_version": "C3-TEST-2"}, **common,
            )
            old_info = old_app.version_info()
            self.assertTrue(old_info["hasUpdate"])
            self.assertEqual(old_info["latestVersion"], "C3-TEST-2")
            self.assertEqual(old_info["latestDisplayVersion"], "C3-TEST-2")
            self.assertEqual(old_info["latestReleaseNotes"], [])

            new_app = workbench.Workbench(
                Path(temp) / "new-state",
                version_fetcher=lambda _url: {
                    "package_version": "C3-TEST-2", "display_version": "V1.2.0",
                    "release_notes": ["新功能一", "新功能二"],
                }, **common,
            )
            new_info = new_app.version_info()
            self.assertTrue(new_info["hasUpdate"])
            self.assertEqual(new_info["latestVersion"], "C3-TEST-2")
            self.assertEqual(new_info["latestDisplayVersion"], "V1.2.0")
            self.assertEqual(new_info["latestReleaseNotes"], ["新功能一", "新功能二"])

    def test_missing_or_malformed_release_notes_never_blocks_version_check(self):
        import settings

        bad_title = "## V1.1.x\n\n1. 写坏的标题\n\n## V1.0.1（旧版）\n\n1. 不该显示的旧说明\n"
        wrong_version = "## V1.0.1（旧版）\n\n1. 与配置不一致的旧说明\n"
        extra_segment = "## V1.1.0.1（多一段）\n\n1. 不应显示\n\n## V1.0.1（旧版）\n\n1. 也不应回退显示\n"
        beta_version = "## V1.1.0-beta（带后缀）\n\n1. 不应显示\n\n## V1.0.1（旧版）\n\n1. 也不应回退显示\n"
        huge_number = "9" * 5000
        cases = (
            None,
            "## V1.2.0\n\n没有编号的说明\n",
            "## V1.2.0\n\n2. 编号从二开始\n",
            bad_title,
            wrong_version,
            extra_segment,
            beta_version,
            f"## V1.2.0\n\n{huge_number}. 超长异常编号\n",
        )
        for content in cases:
            with self.subTest(content=content), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                if content is not None:
                    (root / "更新说明.md").write_text(content, encoding="utf-8")
                self.assertEqual(settings.latest_release(root, expected_version="V1.2.0"), {"version": "", "notes": []})
                if content == bad_title:
                    self.assertEqual(settings.latest_release(root), {"version": "", "notes": []})
                app = workbench.Workbench(
                    root / "state", package_version="C3-TEST-1", display_version="V1.1.0",
                    package_root=root, release_notes_root=root, asset_base_url=COMPANY,
                    version_fetcher=lambda _url: {
                        "package_version": "C3-TEST-2", "display_version": "V1.2.0",
                        "release_notes": settings.latest_release(root, expected_version="V1.2.0")["notes"],
                    }, async_version_check=False,
                )
                info = app.version_info()
                self.assertTrue(info["hasUpdate"])
                self.assertEqual(info["latestDisplayVersion"], "V1.2.0")
                self.assertEqual(info["latestReleaseNotes"], [])
                self.assertEqual(info["currentReleaseNotes"], [])

    def test_download_page_shows_display_version_and_numbered_notes(self):
        import settings
        site = self._site()

        config = dict(settings.load_config())
        config["display_version"] = "V1.2.0"
        page = site.download_page(
            config, {}, release={"version": "V1.2.0", "notes": ["第一条变化", "第二条变化"]},
        ).decode("utf-8")
        self.assertIn("版本 V1.2.0", page)
        self.assertIn("V1.2.0 更新说明", page)
        self.assertIn("<li>第一条变化</li>", page)
        self.assertIn("<li>第二条变化</li>", page)
        self.assertIn(config["package_version"], page)


if __name__ == "__main__":
    unittest.main()
