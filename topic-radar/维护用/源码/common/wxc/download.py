"""按日期范围下载作品：先预览，用户确认后只为范围内、还没下好的作品建任务。

每条作品下载到自己的文件夹（博主文件夹/月.日-标题/），下载器生成的 MP4 文件名保持不变，
真实路径记进素材清单。已经有可用视频的作品直接跳过，不重复下载。
"""

import time
from pathlib import Path

from . import feeds, media
from .api import TASK_ACTIVE, TASK_DONE, TASK_FAILED, TASK_PAUSED, Api, task_files, task_mentions_work, task_status_code, task_status_text
from .manifest import editing
from .util import UserError, human_size, now, range_label, say, scrub
from .works import fetch_into_manifest


def _height(size_text):
    try:
        width, height = str(size_text).lower().split("x")
        return min(int(width), int(height)) if int(width) and int(height) else 0
    except (ValueError, AttributeError):
        return 0


def _tasks_by_work(tasks, work_ids):
    mapping = {wid: [] for wid in work_ids}
    for task in tasks:
        for wid in work_ids:
            if task_mentions_work(task, wid):
                mapping[wid].append(task)
    return mapping


def _existing_file(manifest, work, tasks):
    """找这条作品已经下好的视频：先看清单记录，再看下载器任务里记录的文件，最后看作品文件夹。

    有任务正在下载时不看作品文件夹，免得把下了一半的文件当成已完成。
    """
    recorded = (work.get("下载") or {}).get("MP4")
    if recorded and manifest.abs(recorded).is_file():
        return manifest.abs(recorded)
    root = manifest.folder.resolve()
    for task in tasks:
        if task_status_code(task) != TASK_DONE:
            continue
        for path in task_files(task):
            # 只认这个博主文件夹里的文件；别的文件夹里下过的不算“已有”
            if Path(path).is_file() and root in Path(path).resolve().parents:
                return Path(path)
    if any(task_status_code(t) in TASK_ACTIVE | {TASK_PAUSED} for t in tasks):
        return None
    folder = work.get("文件夹")
    if folder and (manifest.folder / folder).is_dir():
        videos = sorted((manifest.folder / folder).glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        if videos:
            return videos[0]
    return None


def plan(folder, username, start, end, quality, nickname="", api=None, include_pinned=False):
    """预览：抓作品 → 判断每条是“已有”还是“要下载” → 估算大小。不建任务。"""
    if quality not in feeds.QUALITY_CHOICES:
        raise UserError("清晰度只能选：small（省空间）、standard（标准）、original（原画）")
    api = api or Api()
    entries, summary = fetch_into_manifest(folder, username, start, end, nickname=nickname, api=api, include_pinned=include_pinned)
    tasks = api.list_tasks()
    ids = [str(e["id"]) for e in entries]
    by_work = _tasks_by_work(tasks, ids)
    rows = []
    todo = []
    total_size = 0
    with editing(folder) as manifest:
        for entry in entries:
            wid = str(entry["id"])
            work = manifest.works[wid]
            spec, size_text, estimated = feeds.quality_plan(entry, quality)
            existing = _existing_file(manifest, work, by_work[wid])
            row = {
                "发布日期": work["发布日期"],
                "封面标题": work["封面标题"],
                "转发": (work.get("数据") or {}).get("转发"),
                "作品ID": wid,
            }
            if existing:
                probe = media.verify_download(existing, work.get("时长秒") or 0)
                actual = probe.get("宽高") or ""
                download = work.setdefault("下载", {})
                if not probe.get("已检查"):
                    row.update({"处理": "已有文件，但没法检查（缺 ffprobe），先不重下", "原因": probe.get("说明")})
                    download.update({"状态": "待验收", "MP4": manifest.rel(existing), "原因": probe.get("说明")})
                elif not probe.get("通过"):
                    # 已有文件打不开或不完整：不当成品，也不让下载器覆盖它，交给 retry 另下一份
                    reason = probe.get("说明") or probe.get("原因") or "验收不通过"
                    row.update({"处理": "已有文件验收不通过，用 download retry 重下", "原因": reason})
                    download.update({"状态": "验收失败", "MP4": manifest.rel(existing), "原因": reason})
                elif _height(actual) and _height(size_text) and _height(actual) < _height(size_text):
                    row.update({"处理": "重新下载（已有的画质较低）", "已有画质": actual, "画质": size_text, "预计大小": human_size(estimated)})
                    todo.append((entry, spec, size_text))
                    total_size += estimated
                else:
                    row.update({"处理": "已有，跳过", "已有文件": manifest.rel(existing), "已有画质": actual})
                    if download.get("状态") != "已完成":
                        download.update({"状态": "已完成", "MP4": manifest.rel(existing), "实际宽高": actual,
                                         "时长秒": probe.get("时长秒"), "验收": "已有文件，能打开，时长一致"})
            else:
                active = [t for t in by_work[wid] if task_status_code(t) in TASK_ACTIVE | {TASK_PAUSED}]
                if active:
                    row.update({"处理": f"已有下载任务（{task_status_text(active[0])}），不重复建"})
                    download = work.setdefault("下载", {})
                    if download.get("状态") != "下载中":
                        # 以前建的任务也纳入跟进，download wait 会一起验收
                        download.update({"状态": "下载中", "任务ID": int(active[0].get("id") or 0)})
                else:
                    row.update({"处理": "要下载", "画质": size_text, "预计大小": human_size(estimated)})
                    todo.append((entry, spec, size_text))
                    total_size += estimated
            rows.append(row)
        manifest.log("下载预览", f"{range_label(start, end)}，要下载 {len(todo)} 条")
    summary.update({
        "清晰度": feeds.QUALITY_CHOICES[quality],
        "要下载": len(todo),
        "已有跳过": sum(1 for r in rows if r["处理"].startswith("已有，")),
        "已有任务": sum(1 for r in rows if r["处理"].startswith("已有下载任务")),
        "预计总大小": human_size(total_size),
        "明细": rows,
    })
    return todo, by_work, summary


def run(folder, username, start, end, quality, nickname="", api=None, include_pinned=False):
    """确认后执行：为“要下载”的作品建任务并启动。立即返回，用 wait 跟进。"""
    api = api or Api()
    todo, by_work, summary = plan(folder, username, start, end, quality, nickname=nickname, api=api, include_pinned=include_pinned)
    if not todo:
        summary["结果"] = "没有需要下载的作品"
        return summary
    root = Path(folder).expanduser().resolve()
    objects = []
    with editing(folder) as manifest:
        for entry, spec, size_text in todo:
            wid = str(entry["id"])
            target = root / manifest.works[wid]["文件夹"]
            target.mkdir(parents=True, exist_ok=True)
            # 不覆盖下载器里已有的任务；同一规格的任务已存在时由下载器跳过，汇报为失败，用 retry 处理
            config = {"existing_action": "skip"}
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
    with editing(folder) as manifest:
        for index, (entry, spec, size_text) in enumerate(todo):
            wid = str(entry["id"])
            item = results[index] if index < len(results) else {"code": -1, "msg": "下载器没有返回这一条的结果"}
            data = item.get("data") or {}
            work = manifest.works[wid]
            if item.get("code") == 0 and data.get("id"):
                created.append(int(data["id"]))
                work["下载"] = {"状态": "下载中", "任务ID": int(data["id"]), "清晰度": feeds.QUALITY_CHOICES[quality],
                              "规格": spec or "默认", "预计宽高": size_text, "开始时间": now().isoformat()}
            else:
                if data.get("skipped"):
                    reason = "下载器里已有同一条、同一清晰度的任务，没有重复建。需要重下时用 download retry"
                else:
                    reason = scrub(item.get("msg") or "创建失败")
                failures.append({"作品ID": wid, "封面标题": work["封面标题"], "原因": reason})
                work["下载"] = {"状态": "失败", "原因": reason, "清晰度": feeds.QUALITY_CHOICES[quality]}
        manifest.log("开始下载", f"新建 {len(created)} 个任务，失败 {len(failures)} 条")
    start_results = api.start_tasks(created)
    not_started = [r for r in start_results if not r.get("success")]
    summary.update({
        "结果": "已开始下载",
        "新建任务数": len(created),
        "创建失败": failures,
        "启动失败": [{"任务ID": r.get("task_id"), "原因": r.get("error")} for r in not_started],
        "下一步": "运行 `wxc.py download wait --folder ...` 跟进进度并验收，直到全部完成",
    })
    return summary


def wait(folder, timeout=600, interval=5, api=None, quiet=False):
    """跟进下载进度，完成的逐条用 ffprobe 验收并写进清单。超时就返回当前进度，可以再次运行。"""
    api = api or Api()
    deadline = time.time() + timeout
    while True:
        tasks = {int(t.get("id")): t for t in api.list_tasks() if t.get("id") is not None}
        pending = 0
        with editing(folder) as manifest:
            for wid, work in manifest.works.items():
                download = work.get("下载") or {}
                if download.get("状态") == "待验收" and download.get("MP4"):
                    _accept(manifest, work, download, manifest.abs(download["MP4"]))
                    continue
                # 暂停的也要按任务号刷新：续传完成后要能验收
                if download.get("状态") not in ("下载中", "已暂停") or not download.get("任务ID"):
                    continue
                task = tasks.get(int(download.get("任务ID") or 0))
                if not task:
                    download.update({"状态": "失败", "原因": "下载器里找不到这个任务"})
                    continue
                code = task_status_code(task)
                if code == TASK_DONE:
                    path = None
                    for candidate in task_files(task):
                        if Path(candidate).is_file() and candidate.lower().endswith(".mp4"):
                            path = Path(candidate)
                            break
                    if path is None:
                        path = _existing_file(manifest, work, [])
                    if path is None:
                        download.update({"状态": "验收失败", "原因": "任务显示完成，但找不到 MP4 文件"})
                        continue
                    _accept(manifest, work, download, path)
                elif code in TASK_FAILED:
                    download.update({"状态": "失败", "原因": scrub(task.get("error") or task.get("error_message") or task_status_text(task))})
                elif code == TASK_PAUSED:
                    download.update({"状态": "已暂停"})
                    download.pop("进度", None)
                else:
                    pending += 1
                    download["进度"] = task.get("progress")
        if pending == 0 or time.time() >= deadline:
            break
        if not quiet:
            say(f"还有 {pending} 条在下载，{interval} 秒后再看")
        time.sleep(interval)
    return report(folder, pending)


def _accept(manifest, work, download, path):
    """验收一个下好的文件：能打开、时长一致、画质不低于预览时说的。没 ffprobe 时记为待验收。"""
    check = media.verify_download(path, work.get("时长秒") or 0)
    expected = download.get("预计宽高")
    if check.get("通过") and _height(check.get("宽高")) and _height(expected) and _height(check["宽高"]) < _height(expected):
        check["通过"] = False
        check["说明"] = f"画质不对：下到的是 {check['宽高']}，预览时说的是 {expected}"
    if not check.get("已检查"):
        state = "待验收"
    else:
        state = "已完成" if check.get("通过") else "验收失败"
    download.update({
        "MP4": manifest.rel(path),
        "实际宽高": check.get("宽高"),
        "时长秒": check.get("时长秒"),
        "完成时间": now().isoformat(),
        "验收": "能打开，时长一致" if check.get("通过") else check.get("说明") or check.get("原因") or "验收不通过",
        "状态": state,
    })
    if state == "已完成":
        download.pop("原因", None)


def report(folder, pending=None):
    from .manifest import Manifest

    manifest = Manifest.load(folder)
    groups = {}
    for wid, work in manifest.works.items():
        state = (work.get("下载") or {}).get("状态") or "未下载"
        groups.setdefault(state, []).append({"封面标题": work.get("封面标题"), "发布日期": work.get("发布日期"),
                                              "原因": (work.get("下载") or {}).get("原因") or (work.get("下载") or {}).get("验收")})
    result = {state: len(items) for state, items in groups.items()}
    result["未完成明细"] = {state: items for state, items in groups.items() if state not in ("已完成", "未下载")}
    if pending:
        result["说明"] = f"还有 {pending} 条在下载，再运行一次 `download wait` 继续跟进"
    return result


def resume(api=None):
    api = api or Api()
    paused = api.list_tasks(status="3")
    if not paused:
        return {"已继续": False, "说明": "下载器里没有暂停的任务"}
    data = api.start_all_paused()
    return {"已继续": True, "暂停任务数": len(paused), "已提交": data.get("started"), "说明": "原队列继续下载，没有重建任务"}


def retry(folder, username, quality="standard", api=None):
    """失败的作品重新拿一次最新地址再建任务（视频地址有有效期，过期后要重新获取）。"""
    from .manifest import Manifest
    from .util import parse_date

    api = api or Api()
    manifest = Manifest.load(folder)
    failed = [wid for wid, w in manifest.works.items() if (w.get("下载") or {}).get("状态") in ("失败", "验收失败")]
    if not failed:
        return {"说明": "没有失败的作品"}
    dates = sorted(parse_date(manifest.works[w]["发布日期"]) for w in failed)
    entries, _ = api.fetch_feeds(username, dates[0], dates[-1])
    wanted = {str(e["id"]): e for e in entries if str(e["id"]) in failed}
    objects, plans = [], []
    by_name = {name: key for key, name in feeds.QUALITY_CHOICES.items()}
    stamp = now().strftime("%Y%m%d-%H%M%S")
    for wid, entry in wanted.items():
        previous = manifest.works[wid].get("下载") or {}
        # 沿用上次选的清晰度；没记录时才用参数
        chosen = by_name.get(previous.get("清晰度"), quality)
        spec, size_text, _ = feeds.quality_plan(entry, chosen)
        # 重试下到单独的子文件夹，绝不让下载器覆盖或删除原来的文件；新文件验收通过后才登记
        target = manifest.folder / manifest.works[wid]["文件夹"] / f"重试-{stamp}"
        target.mkdir(parents=True, exist_ok=True)
        config = {"existing_action": "duplicate"}
        if spec:
            config["spec"] = spec
        objects.append({"platform": "wxchannels", "content": entry, "download_dir": str(target), "config": config, "auto_start": True})
        plans.append((wid, chosen, spec, size_text, previous.get("MP4")))
    results = api.create_tasks(objects) if objects else []
    restarted, failures = [], []
    with editing(folder) as manifest:
        for (wid, chosen, spec, size_text, old_file), item in zip(plans, results):
            data = item.get("data") or {}
            if item.get("code") == 0 and data.get("id"):
                manifest.works[wid]["下载"] = {"状态": "下载中", "任务ID": int(data["id"]), "清晰度": feeds.QUALITY_CHOICES[chosen],
                                            "规格": spec or "默认", "预计宽高": size_text, "开始时间": now().isoformat(),
                                            "说明": "重新获取地址后重试，下到单独的子文件夹", "旧文件": old_file}
                restarted.append(wid)
            else:
                failures.append({"封面标题": manifest.works[wid].get("封面标题"), "原因": scrub(item.get("msg") or "创建失败")})
    missing = [manifest.works[w]["封面标题"] for w in failed if w not in wanted]
    return {"重试": len(restarted), "重试失败": failures, "账号里找不到": missing,
            "说明": "原来的文件没动；新文件下在作品文件夹里的“重试-时间”子文件夹",
            "下一步": "运行 `download wait` 跟进"}
