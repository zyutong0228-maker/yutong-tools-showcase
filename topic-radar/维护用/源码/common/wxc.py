#!/usr/bin/env python3
"""视频号素材工具命令入口。AI 按 SKILL.md 调用，用户不需要自己敲命令。

所有命令输出 JSON（标准输出），进度提示写在标准错误。出错时退出码为 1，并输出 {"错误": "..."}。
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from wxc.util import StructuredUserError, UserError, emit, resolve_range  # noqa: E402

SKILL_OF = {
    "service": "视频号主页批量下载 或 视频号真实数据抓取",
    "works": "视频号真实数据抓取",
    "download": "视频号主页批量下载",
    "transcribe": "视频转文字、粤语/普通话稿",
    "organize": "视频号真实数据抓取",
    "radar": "视频号关键词选题雷达",
    "setup_tools": "任意一个视频号技能",
}


def need(module):
    try:
        return __import__(f"wxc.{module}", fromlist=[module])
    except ImportError as error:
        if f"wxc.{module}" in str(error) or f"'{module}'" in str(error):
            raise UserError(f"这个功能在技能「{SKILL_OF.get(module, module)}」里，当前技能没有带。请装上那个技能，或使用「视频号素材一条龙」") from error
        raise


def date_range(args, required=True):
    return resolve_range(args.days, args.start_date, args.end_date, args.all, required=required)


def add_radar_range(parser):
    parser.add_argument("--days", type=int, default=0, help="最近 N 天（含今天）")
    parser.add_argument("--start-date", default="", help="开始日期 YYYY-MM-DD（含）")
    parser.add_argument("--end-date", default="", help="结束日期 YYYY-MM-DD（含）")
    parser.add_argument("--all", action="store_true", help="全部作品（只有用户明确要求时才用）")


def add_range(parser):
    add_radar_range(parser)
    parser.add_argument("--include-pinned", action="store_true", help="置顶作品不管日期都算进来（先问过用户）")


def add_account(parser):
    parser.add_argument("--username", default="", help="完整 username，形如 v2_...@finder")
    parser.add_argument("--account-url", default="", help="含 username 的账号链接")
    parser.add_argument("--nickname", default="")


def maybe_excel(folder, always=False, replace_foreign=False):
    """always=False 时只刷新本工具已经生成过的表；用户自己的表永远不覆盖。"""
    from pathlib import Path
    from wxc.manifest import RADAR_RESULT_NAME, Manifest

    folder_path = Path(folder).expanduser().resolve()
    has_manifest = Manifest.exists(folder_path)
    has_radar = (folder_path / RADAR_RESULT_NAME).is_file()
    if not has_manifest and not has_radar:
        return None
    excel = need("excel")
    manifest = None
    if has_manifest:
        manifest = Manifest.load(folder_path)
        manifest.refresh_files()
    if (manifest and manifest.is_radar) or (not has_manifest and has_radar):
        return excel.build_radar_from_folder(folder_path, manifest=manifest, only_if_managed=not always)
    if not always and not replace_foreign and not excel.managed_exists(manifest):
        return None
    return excel.build(manifest, replace_foreign=replace_foreign)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="wxc.py", description="视频号素材工具")
    sub = parser.add_subparsers(dest="group", required=True)

    tools = sub.add_parser("tools", help="本机工具").add_subparsers(dest="action", required=True)
    tools.add_parser("check")
    tools_setup = tools.add_parser("setup", help="自动安装缺的工具（下载器、FFmpeg、SenseVoice、Excel 组件）")
    tools_setup.add_argument("--only", default="", help="只装其中几样，逗号分隔：downloader,ffmpeg,sensevoice,excel")
    tools_setup.add_argument("--force", action="store_true", help="已有的也重装")
    tools_set = tools.add_parser("set")
    for name in ["downloader", "ffmpeg", "ffprobe", "whisper", "model"]:
        tools_set.add_argument(f"--{name}", default="")

    env = sub.add_parser("env", help="下载器、证书、上网设置").add_subparsers(dest="action", required=True)
    env.add_parser("check")
    env.add_parser("install-script", help="安装或更新关键词搜视频需要的全局脚本")
    setup = env.add_parser("setup")
    setup.add_argument("--agree", action="store_true", help="用户已同意安装本机专用证书")
    adopt = env.add_parser("adopt-legacy")
    adopt.add_argument("--from", dest="source", required=True)
    start = env.add_parser("start")
    start.add_argument("--agree", action="store_true", help="用户已同意临时修改上网设置")
    start.add_argument("--upstream", default="", help="上游代理，如 127.0.0.1:7897；默认直连")
    stop = env.add_parser("stop")
    stop.add_argument("--force", action="store_true")
    env.add_parser("status")
    env.add_parser("restore-network")
    watch = env.add_parser("watch", help="内部使用：下载器退出时自动恢复网络")
    watch.add_argument("--pid", type=int, required=True)
    watch.add_argument("--owner-pid", type=int)

    account = sub.add_parser("account").add_subparsers(dest="action", required=True)
    search = account.add_parser("search")
    search.add_argument("--keyword", required=True)

    data = sub.add_parser("data", help="真实互动数据").add_subparsers(dest="action", required=True)
    fetch = data.add_parser("fetch")
    fetch.add_argument("--folder", required=True)
    add_account(fetch)
    add_range(fetch)
    fetch.add_argument("--no-excel", action="store_true")

    excel_cmd = sub.add_parser("excel")
    excel_cmd.add_argument("--folder", required=True)

    download = sub.add_parser("download", help="下载视频").add_subparsers(dest="action", required=True)
    for name in ["plan", "start"]:
        item = download.add_parser(name)
        item.add_argument("--folder", required=True)
        add_account(item)
        add_range(item)
        item.add_argument("--quality", default="standard", choices=["small", "standard", "original"])
        if name == "start":
            item.add_argument("--confirm", action="store_true", help="用户已确认预览结果")
    wait = download.add_parser("wait")
    wait.add_argument("--folder", required=True)
    wait.add_argument("--timeout", type=int, default=600)
    resume = download.add_parser("resume")
    resume.add_argument("--confirm", action="store_true")
    retry = download.add_parser("retry")
    retry.add_argument("--folder", required=True)
    add_account(retry)
    retry.add_argument("--quality", default="standard", choices=["small", "standard", "original"])
    retry.add_argument("--confirm", action="store_true")

    asr = sub.add_parser("transcribe", help="视频转文字").add_subparsers(dest="action", required=True)
    run = asr.add_parser("run")
    run.add_argument("--input", required=True, help="MP4、素材文件夹或博主文件夹")
    run.add_argument("--speed", default="normal", choices=["slow", "normal", "fast"])
    run.add_argument("--language", default="auto", help="auto（自动）、yue（粤语）、zh（中文）")
    run.add_argument("--force", action="store_true", help="重新识别并覆盖原始识别稿（需用户明确要求）")
    run.add_argument("--limit", type=int, default=0, help="这次最多转几条，0 表示全部")
    run.add_argument("--glossary", default="", help="术语词表文件，作为识别提示（只对 Whisper 有效）")
    run.add_argument("--engine", default="auto", choices=["auto", "sensevoice", "whisper"],
                     help="识别引擎：auto 有 SenseVoice 就用它（快很多），否则用 Whisper")
    pending = asr.add_parser("pending")
    pending.add_argument("--input", required=True)
    set_lang = asr.add_parser("set-language")
    set_lang.add_argument("--input", required=True, help="这条视频的 MP4")
    set_lang.add_argument("--language", required=True, choices=["普通话", "粤语", "混合", "其他"])
    set_lang.add_argument("--reason", default="")

    status_cmd = sub.add_parser("status", help="完成情况汇报")
    status_cmd.add_argument("--folder", required=True)

    organize = sub.add_parser("organize", help="整理文件夹").add_subparsers(dest="action", required=True)
    for name in ["forward-names", "strip-forward", "migrate", "undo", "fix-reactions"]:
        item = organize.add_parser(name)
        item.add_argument("--folder", required=True)
        item.add_argument("--confirm", action="store_true")

    search = sub.add_parser("search", help="关键词选题雷达").add_subparsers(dest="action", required=True)
    s_videos = search.add_parser("videos", help="按关键词搜普通短视频并出表")
    s_videos.add_argument("--keyword", action="append", required=True, help="搜索关键词，可重复传多个")
    add_radar_range(s_videos)
    s_videos.add_argument("--pages", type=int, default=6, help="每个关键词最多翻几页（默认 6；所有关键词合计上限 20 页）")
    s_videos.add_argument("--sort", default="forward", choices=["forward", "fav", "like", "comment", "date"])
    s_videos.add_argument("--top", type=int, default=0, help="Excel 只展示主排序前 N 条，0 表示全部")
    s_videos.add_argument("--no-excel", action="store_true")
    s_videos.add_argument("--folder", required=True)

    s_accounts = search.add_parser("accounts", help="按关键词搜博主（不写本地文件）")
    s_accounts.add_argument("--keyword", required=True)
    s_accounts.add_argument("--pages", type=int, default=2, help="最多翻几页（默认 2，每页约 15 个账号）")

    s_by_accounts = search.add_parser("by-accounts", help="备用方案：按选定的多个博主拉近 N 天作品并合并出表")
    s_by_accounts.add_argument("--username", action="append", required=True, help="博主完整 username，可重复传多个")
    add_radar_range(s_by_accounts)
    s_by_accounts.add_argument("--sort", default="forward", choices=["forward", "fav", "like", "comment", "date"])
    s_by_accounts.add_argument("--top", type=int, default=0)
    s_by_accounts.add_argument("--no-excel", action="store_true")
    s_by_accounts.add_argument("--folder", required=True)

    for act in ["download-plan", "download-start"]:
        item = search.add_parser(act, help="挑中雷达里的视频预览或开始下载")
        item.add_argument("--folder", required=True)
        item.add_argument("--pick", default="", help="按主排序序号挑选，如 1,3,5 或 1-3")
        item.add_argument("--ids", default="", help="按作品ID挑选，逗号分隔")
        item.add_argument("--quality", default="standard", choices=["small", "standard", "original"])
        if act == "download-start":
            item.add_argument("--confirm", action="store_true", help="用户已确认预览结果")

    s_retry = search.add_parser("download-retry", help="重试雷达文件夹里下载失败的视频")
    s_retry.add_argument("--folder", required=True)
    s_retry.add_argument("--quality", default="standard", choices=["small", "standard", "original"])
    s_retry.add_argument("--confirm", action="store_true")

    s_excel = search.add_parser("excel", help="从雷达结果重新生成 Excel")
    s_excel.add_argument("--folder", required=True)
    s_excel.add_argument("--sort", default="", choices=["", "forward", "fav", "like", "comment", "date"])
    s_excel.add_argument("--top", type=int, default=-1)

    args = parser.parse_args(argv)
    return dispatch(args)


def dispatch(args):
    group, action = args.group, getattr(args, "action", None)

    uses_downloader = (
        group in ("account", "data", "download")
        or group == "search" and action != "excel"
        or group == "env" and action not in ("check", "watch")
    )
    needs_user_agreement = group == "env" and action in ("setup", "start") and not args.agree
    if uses_downloader and not needs_user_agreement:
        # 缺模块时仍走原来的技能提示（例如只安装了转文字技能）。
        from importlib.util import find_spec

        if find_spec("wxc.service"):
            with need("service").runtime_lock():
                return _dispatch(args)
    return _dispatch(args)


def _dispatch(args):
    group, action = args.group, getattr(args, "action", None)

    if group == "tools":
        from wxc import paths

        if action == "setup":
            setup_tools = need("setup_tools")
            parts = [x.strip() for x in args.only.split(",") if x.strip()] or list(setup_tools.PARTS)
            bad = [x for x in parts if x not in setup_tools.PARTS]
            if bad:
                raise UserError("不认识：" + "、".join(bad) + "。只能是 downloader、ffmpeg、sensevoice、excel")
            return setup_tools.setup(parts, force=args.force)
        if action == "set":
            saved = paths.save_tools({k: getattr(args, k) for k in ["downloader", "ffmpeg", "ffprobe", "whisper", "model"]})
            return {"已保存": saved, "保存位置": str(paths.tools_file())}
        result = {name: paths.tool_report(name) for name in paths.TOOL_ENV}
        found = paths.find_sensevoice()
        result["sensevoice"] = {"名称": "SenseVoice（更快的语音识别，支持粤语）", "找到": bool(found),
                                "路径": str(found["model"]) if found else "",
                                "说明": "找到时转文字默认用它；没有时用 Whisper"}
        optional = ["ffprobe"] + (["whisper", "model"] if found else [])
        for name in optional:
            result[name]["必需"] = False
            result[name]["说明"] = "可选，没有也行" + ("（有 FFmpeg 就能检查视频）" if name == "ffprobe" else "（已有 SenseVoice）")
        missing = [result[k]["名称"] for k in ("downloader", "ffmpeg", "sensevoice") if not result[k]["找到"]]
        result["缺的"] = missing
        if missing:
            result["下一步"] = "运行 `wxc.py tools setup` 自动安装"
        return result

    if group == "env":
        service = need("service")
        if action == "check":
            return service.check()
        if action == "install-script":
            return need("radar").install_script()
        if action == "setup":
            if not args.agree:
                raise UserError("安装证书前要先征得用户同意，然后加 --agree")
            return service.install_certificate()
        if action == "adopt-legacy":
            return service.adopt_legacy(args.source)
        if action == "start":
            if not args.agree:
                raise UserError("启动会临时修改上网设置，要先征得用户同意，然后加 --agree")
            return service.start(args.upstream)
        if action == "stop":
            return service.stop(force=args.force)
        if action == "status":
            return service.status()
        if action == "restore-network":
            return service.restore_network()
        if action == "watch":
            return service.watch(args.pid, owner_pid=args.owner_pid)

    if group == "account":
        api = need("api")
        return {"候选账号": api.Api().search_accounts(args.keyword), "提醒": "把昵称和完整 username 给用户看，让用户确认是哪一个"}

    if group == "data":
        works = need("works")
        start, end = date_range(args)
        username = works.resolve_username(args.username, args.account_url)
        _, summary = works.fetch_into_manifest(args.folder, username, start, end, nickname=args.nickname,
                                               include_pinned=args.include_pinned)
        if not args.no_excel:
            summary["Excel"] = maybe_excel(args.folder, always=True)
        from wxc.manifest import Manifest

        manifest = Manifest.load(args.folder)
        top = [wid for wid in manifest.sorted_ids("转发")][:10]
        summary["转发量前十"] = works.preview_rows(manifest, top)
        return summary

    if group == "excel":
        result = maybe_excel(args.folder, always=True)
        if result is None:
            raise UserError("这个文件夹还没有素材清单或雷达结果")
        return result

    if group == "download":
        download = need("download")
        if action in ("plan", "start"):
            works = need("works")
            start, end = date_range(args)
            username = works.resolve_username(args.username, args.account_url)
            if action == "plan" or not args.confirm:
                _, _, summary = download.plan(args.folder, username, start, end, args.quality, nickname=args.nickname,
                                              include_pinned=args.include_pinned)
                summary["说明"] = "这只是预览，没有建任务。把要下载的数量、清晰度和预计大小告诉用户，确认后用 download start --confirm"
                return summary
            return download.run(args.folder, username, start, end, args.quality, nickname=args.nickname,
                                include_pinned=args.include_pinned)
        if action == "wait":
            result = download.wait(args.folder, timeout=args.timeout)
            result["Excel"] = maybe_excel(args.folder)
            return result
        if action == "resume":
            if not args.confirm:
                raise UserError("继续暂停的下载前要用户明确说“继续”，然后加 --confirm")
            return download.resume()
        if action == "retry":
            if not args.confirm:
                raise UserError("重试前要用户同意，然后加 --confirm")
            works = need("works")
            return download.retry(args.folder, works.resolve_username(args.username, args.account_url), args.quality)

    if group == "transcribe":
        transcribe = need("transcribe")
        if action == "run":
            result = transcribe.run(args.input, speed=args.speed, lang=args.language, force=args.force,
                                    limit=args.limit, glossary=args.glossary or None,
                                    engine_choice=args.engine)
            from wxc.manifest import find_manifest_for

            folder = find_manifest_for(args.input)
            if folder:
                result["Excel"] = maybe_excel(folder)
            return result
        if action == "pending":
            return transcribe.pending_drafts(args.input)
        if action == "set-language":
            result = transcribe.set_language(args.input, args.language, args.reason)
            from wxc.manifest import find_manifest_for

            folder = find_manifest_for(args.input)
            if folder:
                maybe_excel(folder)
            return result

    if group == "status":
        report = need("report")
        result = report.status(args.folder)
        result["Excel"] = maybe_excel(args.folder)
        return result

    if group == "organize":
        if action == "fix-reactions":
            return need("reaction_migration").fix_reactions(args.folder, confirm=args.confirm)
        organize = need("organize")
        if action == "forward-names":
            result = organize.rename_by_forward(args.folder, confirm=args.confirm)
        elif action == "strip-forward":
            result = organize.strip_forward(args.folder, confirm=args.confirm)
        elif action == "migrate":
            result = organize.migrate(args.folder, confirm=args.confirm)
        else:
            result = organize.undo(args.folder, confirm=args.confirm)
        if args.confirm:
            # 旧素材登记：旧版的表先备份再换成新表；其他整理只刷新本工具的表
            result["Excel"] = maybe_excel(args.folder, replace_foreign=(action == "migrate"))
        return result

    if group == "search":
        radar = need("radar")
        if action == "videos":
            start, end = date_range(args)
            return radar.search_videos(
                args.keyword, start, end, args.folder,
                pages=args.pages, sort_by=args.sort, top=args.top, no_excel=args.no_excel,
            )
        if action == "accounts":
            return radar.search_accounts(args.keyword, pages=args.pages)
        if action == "by-accounts":
            start, end = date_range(args)
            return radar.search_by_accounts(
                args.username, start, end, args.folder,
                sort_by=args.sort, top=args.top, no_excel=args.no_excel,
            )
        if action in ("download-plan", "download-start"):
            if action == "download-plan" or not args.confirm:
                _, _, summary = radar.download_plan(args.folder, pick=args.pick, ids=args.ids, quality=args.quality)
                return summary
            return radar.download_start(args.folder, pick=args.pick, ids=args.ids, quality=args.quality)
        if action == "download-retry":
            if not args.confirm:
                raise UserError("重试前要用户同意，然后加 --confirm")
            return radar.download_retry(args.folder, quality=args.quality)
        if action == "excel":
            from wxc.manifest import Manifest

            excel = need("excel")
            manifest = Manifest.load(args.folder) if Manifest.exists(args.folder) else None
            if manifest:
                manifest.refresh_files()
            return excel.build_radar_from_folder(
                args.folder, manifest=manifest, sort_by=args.sort or None, top=args.top,
            )

    raise UserError("不认识的命令")


if __name__ == "__main__":
    try:
        emit(main())
    except StructuredUserError as error:
        emit(error.payload)
        sys.exit(1)
    except UserError as error:
        emit({"错误": str(error)})
        sys.exit(1)
    except KeyboardInterrupt:
        emit({"错误": "被中断了。已经完成的部分都记在素材清单里，重新运行会接着做"})
        sys.exit(130)
    except Exception as error:  # 程序本身的错误：完整信息写到标准错误，便于排查
        import traceback

        traceback.print_exc()
        emit({"错误": f"程序出错（{type(error).__name__}）：{error}。这是工具的问题，不是你操作错了，请把这段信息发给维护的人"})
        sys.exit(1)
