#!/usr/bin/env python3
"""视频号一键下载：双击 视频号下载.command 打开，一步步问，不需要 AI。

流程：检查 → 启动下载器（临时改上网设置）→ 等微信页面连上 → 选博主 → 选时间、清晰度
→ 预览 → 确认后下载 → 跟到下完 → 恢复上网设置。
不管怎么结束（下完、出错、按 Ctrl+C、直接关窗口），都会恢复上网设置。
"""

import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from wxc import download, feeds, service, util  # noqa: E402
from wxc.api import Api  # noqa: E402
from wxc.manifest import MANIFEST_NAME, Manifest  # noqa: E402

WORKSPACE = Path(os.environ.get("WXC_WORKSPACE") or Path.cwd()).resolve()
MATERIAL_ROOT = WORKSPACE / "视频号素材"
_started_by_us = False


# ---------------- 输入输出 ----------------

def line(text=""):
    print(text, flush=True)


def title(text):
    line()
    line("━" * 40)
    line(text)
    line("━" * 40)


def ask(prompt, default=None):
    hint = f"（直接回车 = {default}）" if default not in (None, "") else ""
    try:
        value = input(f"{prompt}{hint}：").strip()
    except EOFError:
        raise SystemExit(0)
    return value if value else (default if default is not None else "")


def ask_choice(prompt, options, default=1):
    for index, text in enumerate(options, 1):
        line(f"  {index}. {text}")
    while True:
        value = ask(prompt, str(default) if default else None)
        if value.isdigit() and 1 <= int(value) <= len(options):
            return int(value)
        line(f"  请输入 1 到 {len(options)} 之间的数字")


def ask_yes(prompt, default=True):
    while True:
        value = ask(prompt + "（y = 是，n = 否）", "y" if default else "n").lower()
        if value in ("y", "yes", "是", "好", "1"):
            return True
        if value in ("n", "no", "否", "不", "2"):
            return False
        line("  请输入 y 或 n")


def ask_date(prompt):
    while True:
        value = ask(prompt + "，例如 2026-05-10")
        try:
            return util.parse_date(value).isoformat()
        except util.UserError as error:
            line(f"  {error}")


# ---------------- 收尾：保证网络恢复 ----------------

def cleanup():
    if not _started_by_us:
        return
    line()
    line("正在关闭下载器、把上网设置改回原样……")
    try:
        result = service.stop()
        if result.get("全部正常"):
            line("✅ 上网设置已经改回原样。")
        else:
            line("⚠️ 上网设置可能没完全改回去。请手动处理：" + (result.get("手动处理") or service.manual_restore_hint()))
    except Exception as error:  # noqa: BLE001
        line(f"⚠️ 恢复上网设置时出错：{error}")
        line("请手动处理：" + service.manual_restore_hint())


def on_signal(signum, _frame):
    sys.exit(128 + signum)


# ---------------- 各步骤 ----------------

def step_check():
    title("第 1 步：检查电脑")
    info = service.check()
    downloader = info.get("下载器") or {}
    if downloader.get("匹配") is False or not downloader.get("路径"):
        line("❌ 没找到能在这台电脑上运行的视频号下载器：")
        for note in downloader.get("提示") or []:
            line("   " + note)
        raise SystemExit(1)
    line("✅ 下载器正常")
    if not info.get("专用证书已信任"):
        legacy = [x for x in info.get("旧版运行目录") or [] if x.get("有证书")]
        line("这台电脑还没有下载器用的专用“通行证”（证书）。")
        line("它只装在这台电脑上，用来读取视频号的数据，不会发给任何人。装的时候系统可能要你输入开机密码。")
        if not ask_yes("现在装吗"):
            raise SystemExit(0)
        if legacy:
            service.adopt_legacy(legacy[0]["目录"])
            line("✅ 已沿用以前装过的证书")
        if not service.cert_trusted():
            service.install_certificate()
            line("✅ 证书已安装")
    else:
        line("✅ 证书正常")
    try:
        import openpyxl  # noqa: F401
        return True
    except ImportError:
        line("（提示：这台电脑没装 Excel 组件，下载完不会生成 Excel 表，不影响下载）")
        return False


def step_start(max_running):
    global _started_by_us
    title("第 2 步：启动下载器")
    line("要临时改一下电脑的上网设置，让微信的网络先经过下载器。下完、出错或关掉这个窗口，都会自动改回原样。")
    if not ask_yes("可以开始吗"):
        raise SystemExit(0)
    result = service.start(max_running=max_running)
    _started_by_us = bool(result.get("启动"))
    line("✅ 下载器已启动" if result.get("启动") else "✅ 下载器已经在运行，直接用")


def step_connect(api):
    title("第 3 步：连上视频号")
    if api.channels_connected():
        line("✅ 已连上")
        return
    line("请在电脑微信里打开要下载的博主主页（已经开着的话，往下拉一下刷新）。")
    line("连上后会自动继续……（最多等 5 分钟）")
    for second in range(300):
        if api.channels_connected():
            line("✅ 已连上")
            return
        if second and second % 30 == 0:
            line(f"  还在等……已经 {second} 秒。请确认微信里打开的是视频号博主主页，并刷新一下")
        time.sleep(1)
    line("❌ 5 分钟都没连上。请重启微信后再试。")
    raise SystemExit(1)


def known_bloggers():
    found = []
    if MATERIAL_ROOT.is_dir():
        for path in sorted(MATERIAL_ROOT.iterdir()):
            if (path / MANIFEST_NAME).is_file():
                account = Manifest.load(path).data.get("账号") or {}
                if account.get("username"):
                    found.append((account.get("昵称") or path.name, account["username"], path))
    return found


def parse_search(data):
    """从搜索结果里取出账号。正常结构是 data.infoList[].contact，认不出时在整个结果里找。"""
    items = []
    info_list = ((data or {}).get("data") or {}).get("infoList") if isinstance(data, dict) else None
    if isinstance(info_list, list):
        for item in info_list:
            contact = item.get("contact") or {}
            if contact.get("username"):
                items.append({
                    "username": contact["username"],
                    "昵称": contact.get("nickname") or "",
                    "认证": item.get("highlightProfession") or (contact.get("authInfo") or {}).get("authProfession") or "",
                    "简介": (contact.get("signature") or "").replace("\n", " ")[:30],
                })
        return items

    def walk(value):
        if isinstance(value, dict):
            if str(value.get("username", "")).endswith("@finder"):
                items.append({"username": value["username"], "昵称": value.get("nickname") or "", "认证": "", "简介": ""})
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(data)
    unique = {x["username"]: x for x in items}
    return list(unique.values())


def step_blogger(api):
    title("第 4 步：选博主")
    known = known_bloggers()
    if known:
        options = [f"{name}（以前下过，放在 {path.name}）" for name, _, path in known] + ["搜索别的博主"]
        choice = ask_choice("选哪个？输入数字", options, default=1)
        if choice <= len(known):
            name, username, path = known[choice - 1]
            return name, username, path
    old = [p for p in sorted(MATERIAL_ROOT.iterdir()) if p.is_dir() and not (p / MANIFEST_NAME).is_file()] if MATERIAL_ROOT.is_dir() else []
    if old:
        line("提示：下载到以前的文件夹时，存放位置请填那个文件夹，已有的视频会自动登记、不会重下：")
        for path in old:
            line(f"  {path}")
    while True:
        keyword = ask("请输入博主昵称")
        if not keyword:
            continue
        candidates = parse_search(api.search_accounts(keyword))
        if not candidates:
            line("  没搜到，换个关键词试试（比如只输入昵称里的几个字）")
            continue
        candidates = candidates[:10]
        options = []
        for item in candidates:
            extra = "，".join(x for x in [item["认证"], item["简介"]] if x)
            options.append(item["昵称"] + (f"（{extra}）" if extra else ""))
        options.append("都不是，重新搜")
        choice = ask_choice("是哪个？输入数字", options, default=None)
        if choice <= len(candidates):
            picked = candidates[choice - 1]
            default_folder = MATERIAL_ROOT / util.safe_name(picked["昵称"], 60)
            folder = Path(ask("存到哪个文件夹", str(default_folder))).expanduser()
            register_old(folder)
            return picked["昵称"], picked["username"], folder


def register_old(folder):
    """文件夹是旧版做的（有旧表、没有素材清单）时，先把已有的视频登记上，免得全部重下。"""
    from wxc import organize

    folder = Path(folder)
    if not folder.is_dir() or (folder / MANIFEST_NAME).is_file():
        return
    has_old = (folder / "作品数据总表.xlsx").is_file() or (folder / "真实作品数据.json").is_file()
    if not has_old:
        if any(folder.rglob("*.mp4")):
            line("⚠️ 这个文件夹里已经有视频，但没有记录是哪条作品，程序认不出来，可能会重复下载。")
            if not ask_yes("还是用这个文件夹吗", default=False):
                raise SystemExit(0)
        return
    line("这个文件夹是以前用旧版整理的，先把已有的视频登记上，避免重复下载……")
    preview = organize.migrate(folder)
    if preview.get("问题"):
        line("⚠️ 登记时发现问题，先不继续：")
        for item in preview["问题"][:10]:
            line("  " + item)
        raise SystemExit(1)
    moves = preview.get("要移动的文件") or 0
    if moves:
        line(f"要把 {moves} 个平铺的文件移进各自的文件夹（每条作品一个文件夹），以后可以撤销。")
        if not ask_yes("可以吗"):
            raise SystemExit(0)
    result = organize.migrate(folder, confirm=True)
    line(f"✅ 已登记 {result.get('作品数')} 条" + (f"，移动了 {moves} 个文件" if moves else "，没有移动任何文件"))


def step_options():
    title("第 5 步：选时间和清晰度")
    which = ask_choice("下哪段时间？输入数字", ["全部作品", "最近几天", "某天到某天"], default=1)
    if which == 1:
        days, start, end, all_works = 0, "", "", True
    elif which == 2:
        while True:
            value = ask("最近几天（含今天）", "7")
            if value.isdigit() and int(value) > 0:
                break
            line("  请输入大于 0 的数字")
        days, start, end, all_works = int(value), "", "", False
    else:
        start = ask_date("开始日期")
        end = ask_date("结束日期")
        days, all_works = 0, False
    start_date, end_date = util.resolve_range(days, start, end, all_works)
    line(f"  时间：{util.range_label(start_date, end_date)}")
    quality = ask_choice("要什么清晰度？输入数字", ["标准（一般 720p）", "省空间（一般 576p，文件约小一半）"], default=1)
    return start_date, end_date, ("standard" if quality == 1 else "small")


def show_plan(summary):
    line()
    line(f"共 {summary.get('本次作品数', 0)} 条作品：要下载 {summary.get('要下载', 0)} 条，"
         f"已有跳过 {summary.get('已有跳过', 0)} 条，预计 {summary.get('预计总大小')}")
    rows = summary.get("明细") or []
    for row in rows[:15]:
        line(f"  {row.get('发布日期')}  {str(row.get('封面标题'))[:24]:<24}  转发 {row.get('转发')}  → {row.get('处理')}")
    if len(rows) > 15:
        line(f"  ……还有 {len(rows) - 15} 条")
    if summary.get("提醒"):
        line("⚠️ " + summary["提醒"])


def step_plan(folder, username, nickname, start, end, quality):
    title("第 6 步：预览")
    line("正在读取作品列表……")
    include_pinned = False
    _, _, summary = download.plan(folder, username, start, end, quality, nickname=nickname)
    pinned = summary.get("置顶作品") or []
    if pinned:
        line(f"这个博主主页上置顶了 {len(pinned)} 条不在所选时间内的作品：")
        for item in pinned:
            line(f"  {item['发布日期']}  {item['标题'][:30]}")
        if ask_yes("要把它们也一起下载吗", default=False):
            include_pinned = True
            _, _, summary = download.plan(folder, username, start, end, quality, nickname=nickname, include_pinned=True)
    show_plan(summary)
    return summary, include_pinned


def follow(folder, total, started=None):
    """跟着下载进度：每下好一条打一行；每 2 分钟报一次总进度。"""
    started = started or time.time()
    seen = {wid: (w.get("下载") or {}).get("状态") for wid, w in Manifest.load(folder).works.items()}
    tracked = {wid for wid, state in seen.items() if state in ("下载中", "已暂停", "待验收")}
    total = total or len(tracked)
    finished = 0
    last_beat = time.time()
    while True:
        report = download.wait(folder, timeout=15, interval=5, quiet=True)
        for wid, work in Manifest.load(folder).works.items():
            info = work.get("下载") or {}
            state = info.get("状态")
            if state == seen.get(wid):
                continue
            if state in ("下载中", "已暂停", "待验收"):
                tracked.add(wid)
            seen[wid] = state
            if wid not in tracked:
                continue
            label = f"{str(work.get('发布日期', ''))[5:]}  {str(work.get('封面标题'))[:22]}"
            if state == "已完成":
                finished += 1
                line(f"✅ [{finished}/{total}] {label}（{info.get('实际宽高') or ''}）")
            elif state in ("失败", "验收失败"):
                finished += 1
                line(f"❌ [{finished}/{total}] {label}：{info.get('原因') or info.get('验收') or state}")
        if not (report.get("下载中") or 0):
            break
        if time.time() - last_beat >= 120:
            minutes = int((time.time() - started) // 60)
            line(f"   …还在下：已处理 {finished}/{total} 条，已用 {minutes} 分钟")
            last_beat = time.time()


def step_download(folder, username, nickname, start, end, quality, include_pinned, summary):
    title("第 7 步：下载")
    new_count = summary.get("要下载") or 0
    old_count = summary.get("已有任务") or 0
    if not new_count and not old_count:
        line("没有需要下载的作品。")
        return
    if new_count and old_count:
        text = f"开始下载这 {new_count} 条，并接着下上次没下完的 {old_count} 条吗"
    elif new_count:
        text = f"开始下载这 {new_count} 条吗"
    else:
        text = f"上次有 {old_count} 条没下完，接着下吗"
    if not ask_yes(text):
        raise SystemExit(0)
    total = 0
    if new_count:
        result = download.run(folder, username, start, end, quality, nickname=nickname, include_pinned=include_pinned)
        if result.get("创建失败"):
            line(f"⚠️ {len(result['创建失败'])} 条没能开始下载：")
            for item in result["创建失败"]:
                line(f"  {item.get('封面标题')}：{item.get('原因')}")
        total += result.get("新建任务数", 0)
    if old_count:
        # 上次中断留下的任务：让下载器接着下（等待中、暂停、失败的都重新开始）
        Api().post("/api/v1/download_task/start_all", {})
        total += old_count
    line(f"开始下载 {total} 条，每下好一条显示一行。可以去做别的，别关这个窗口，也别关微信里的博主主页。")
    follow(folder, total)


def step_retry(folder, username):
    manifest = Manifest.load(folder)
    failed = [w for w in manifest.works.values() if (w.get("下载") or {}).get("状态") in ("失败", "验收失败")]
    if not failed:
        return
    line(f"⚠️ 有 {len(failed)} 条没下好：")
    for work in failed[:20]:
        line(f"  {work.get('发布日期')}  {str(work.get('封面标题'))[:24]}：{(work.get('下载') or {}).get('原因') or (work.get('下载') or {}).get('验收')}")
    if ask_yes("重新下载这几条吗（原来的文件不会被删）"):
        result = download.retry(folder, username)
        line(f"  重新开始 {result.get('重试', 0)} 条")
        follow(folder, result.get("重试", 0))


def step_finish(folder, has_excel):
    title("完成")
    manifest = Manifest.load(folder)
    manifest.refresh_files()
    states = {}
    problems = []
    for work in manifest.works.values():
        download_info = work.get("下载") or {}
        state = download_info.get("状态") or "未下载"
        states[state] = states.get(state, 0) + 1
        if state not in ("已完成", "未下载"):
            problems.append(f"  {work.get('发布日期')}  {str(work.get('封面标题'))[:24]}：{state}，{download_info.get('原因') or download_info.get('验收') or ''}")
    line("这个文件夹里：" + "，".join(f"{k} {v} 条" for k, v in states.items()))
    for item in problems[:20]:
        line(item)
    if has_excel:
        try:
            from wxc import excel

            result = excel.build(manifest)
            line(f"📊 数据表：{result['Excel']}")
        except Exception as error:  # noqa: BLE001
            line(f"（Excel 没生成：{error}）")
    line(f"📁 视频在：{folder}")


def run_download():
    has_excel = step_check()
    while True:
        value = ask("同时下载几条？填 3（稳）或 5（可能更快，也可能被限速）", "3")
        if value in ("3", "5"):
            max_running = int(value)
            break
        line("  请填 3 或 5")
    step_start(max_running)
    api = Api()
    step_connect(api)
    nickname, username, folder = step_blogger(api)
    line(f"  博主：{nickname}")
    line(f"  文件夹：{folder}")
    start, end, quality = step_options()
    summary, include_pinned = step_plan(folder, username, nickname, start, end, quality)
    step_download(folder, username, nickname, start, end, quality, include_pinned, summary)
    step_retry(folder, username)
    step_finish(folder, has_excel)


def main():
    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, on_signal)  # 直接关掉终端窗口
    title("视频号一键下载")
    line("随时可以按 Ctrl+C 退出，上网设置会自动改回原样。")
    with service.runtime_lock():
        try:
            run_download()
        finally:
            cleanup()


if __name__ == "__main__":
    try:
        main()
    except util.UserError as error:
        line()
        line(f"❌ {error}")
    except SystemExit:
        pass
    except Exception as error:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        line(f"❌ 程序出错了：{error}。这是工具的问题，不是你操作错了，请截图发给维护的人。")
    finally:
        line()
        try:
            input("按回车键关闭窗口……")
        except (EOFError, KeyboardInterrupt):
            pass
