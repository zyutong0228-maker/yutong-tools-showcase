"""和本机下载器（127.0.0.1:2022）通信。

接口说明来自 ltaoo/wx_channels_download 的 docs/public/openapi。
原始作品数据里含带签名的视频地址和 decodeKey。本工具不把它们写进素材清单、Excel 或输出；
但下载器自己会把下载地址和解密信息存进运行目录的 data.db，所以 ~/.wx-channels/ 整个目录
（data.db、日志、上网设置备份、证书私钥）都是这台电脑的敏感文件，不能拷给别人或打包。
"""

import itertools
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .paths import API_BASE
from .util import PageDisconnected, UserError, from_timestamp, in_range, say, scrub

_PROBE_SEQ = itertools.count(1)

TASK_STATUS = {
    0: "等待中",
    1: "准备中",
    2: "下载中",
    3: "已暂停",
    4: "合并中",
    5: "已完成",
    6: "失败",
    7: "已取消",
}
TASK_DONE = 5
TASK_FAILED = {6, 7}
TASK_ACTIVE = {0, 1, 2, 4}
TASK_PAUSED = 3


class ApiUnavailable(UserError):
    pass


class Api:
    def __init__(self, base=API_BASE, timeout=60):
        self.base = base.rstrip("/")
        self.timeout = timeout

    def _request(self, path, payload=None, query=None):
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                result = json.load(response)
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as error:
            reason = getattr(error, "reason", error)
            if isinstance(error, TimeoutError) or isinstance(reason, TimeoutError):
                raise ApiUnavailable(
                    f"本机下载器 {self.timeout:g} 秒内没有回应（微信视频号页面可能还在加载），请稍等几秒再试"
                ) from error
            raise ApiUnavailable("连不上本机下载器（127.0.0.1:2022）。请先运行 `wxc.py env start`，或用 `wxc.py env status` 检查") from error
        if not isinstance(result, dict):
            raise UserError(f"下载器返回了无法识别的内容：{str(result)[:200]}")
        if result.get("code") not in (0, None):
            raise UserError(f"下载器报错：{result.get('msg') or result}")
        return result

    def get(self, path, **query):
        return self._request(path, query={k: v for k, v in query.items() if v not in (None, "")})

    def post(self, path, payload):
        return self._request(path, payload=payload)

    # ---- 服务与页面 ----

    def alive(self):
        try:
            self.get("/api/v1/download_task/list", page=1, page_size=1)
            return True
        except ApiUnavailable:
            return False
        except UserError:
            return True

    def channels_connected(self):
        try:
            result = self.get("/api/channels/status")
        except UserError:
            return False
        return bool((result.get("data") or {}).get("available"))

    def require_channels(self):
        if not self.channels_connected():
            raise UserError("微信里的视频号页面还没连上。请在电脑微信打开目标博主的主页或任意作品页，保持页面开着，再试一次")

    def search_accounts(self, keyword):
        self.require_channels()
        result = self.get("/api/channels/contact/search", keyword=keyword)
        return result.get("data")

    def search_raw(self, keyword, next_marker=""):
        self.require_channels()
        result = self.get("/api/channels/contact/search", keyword=keyword, next_marker=next_marker)
        return result.get("data") or {}

    def probe_radar(self):
        self.require_channels()
        # 下载器会对 /api/channels/contact/search 按参数做内存缓存；
        # 每次探活附带不同的 next_marker 绕过缓存，确保拿到微信页面的最新状态。
        bust = f"{int(time.time() * 1000)}-{next(_PROBE_SEQ)}"
        result = self.get("/api/channels/contact/search", keyword="wxcScene:probe", next_marker=bust)
        return result.get("data") or {}

    def fetch_feed_profile(self, oid="", nid="", eid=""):
        self.require_channels()
        query = {}
        if oid and nid:
            query["oid"] = str(oid)
            query["nid"] = str(nid)
        elif eid:
            query["eid"] = str(eid)
        else:
            return None
        result = self.get("/api/channels/feed/profile", **query)
        data = result.get("data") or {}
        if not isinstance(data, dict) or data.get("errCode") not in (0, None):
            return None
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        obj = inner.get("object") or data.get("object")
        return obj if isinstance(obj, dict) and obj.get("id") else None

    def parse_sph(self, url):
        self.require_channels()
        try:
            result = self.get("/api/channels/parse_sph", url=url)
        except ApiUnavailable as error:
            if isinstance(error.__cause__, urllib.error.HTTPError) and error.__cause__.code == 400:
                return None
            raise
        data = result.get("data") or {}
        if not isinstance(data, dict) or data.get("errCode") not in (0, None):
            return None
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        obj = inner.get("object") or data.get("object")
        return obj if isinstance(obj, dict) and obj.get("id") else None

    # ---- 作品列表 ----

    def fetch_feeds(self, username, start=None, end=None, max_pages=500, pause=0.2,
                    include_pinned=False, checkpoint=None, max_results=None):
        """翻页拿到账号作品，按发布日期筛选，按作品 ID 去重。

        置顶：主页最前面的置顶作品可能是很久以前发的。默认和其他作品一样按发布日期筛选
        （范围外的置顶作品不算）；include_pinned=True 时置顶作品不管日期都算进来。
        找到的置顶作品放在扫描信息的“置顶作品”里，由 AI 问用户算不算。

        停止规则：置顶作品不参与日期判断；连续两页的作品全部早于开始日期才停。
        指定 max_results 时，范围内的非置顶作品凑够这个数也正常停止，不再翻后面的历史页。
        翻到 max_pages 仍没结束时如实标记“未翻完”。返回 (筛选后的原始作品列表[新→旧], 扫描信息)。
        """
        def wait_or_check(delay=0):
            if checkpoint is not None:
                checkpoint(delay)
            elif delay:
                time.sleep(delay)

        self.require_channels()
        selected = {}
        pinned = []
        pinned_work_ids = set()
        marker = ""
        scanned = 0
        pages = 0
        older_streak = 0
        empty_streak = 0
        seen_markers = set()
        problem = ""
        finished = False
        latest = None
        nickname = ""
        page_disconnected = False

        def continue_fetching(delay=0):
            nonlocal problem, page_disconnected
            try:
                wait_or_check(delay)
            except PageDisconnected as error:
                if not selected:
                    raise
                problem = scrub(error)
                page_disconnected = True
                return False
            return True

        for page in range(1, max_pages + 1):
            if not continue_fetching():
                break
            query = {"username": username}
            if marker:
                query["next_marker"] = marker
            payload = self.get("/api/channels/contact/feed/list", **query)
            if not isinstance(payload, dict):
                if page == 1:
                    raise UserError("拉取博主主页接口返回结构异常")
                problem = f"第 {page} 页返回结构异常"
                break
            outer = payload.get("data")
            inner = outer.get("data") if isinstance(outer, dict) else None
            err_msg = ""
            for layer in (payload, outer, inner):
                if isinstance(layer, dict) and layer.get("errCode") not in (0, None):
                    err_msg = layer.get("errMsg") or f"错误码 {layer.get('errCode')}"
                    break
            if err_msg:
                if page == 1:
                    raise UserError(f"拉取博主主页失败：{scrub(err_msg)}")
                problem = f"第 {page} 页接口报错：{scrub(err_msg)}"
                break
            data = inner if isinstance(inner, dict) else {}
            if not nickname:
                nickname = (data.get("contact") or {}).get("nickname") or ""
            objects = [e for e in (data.get("object") or []) if int(e.get("createtime") or 0) and "id" in e]
            pages = page
            scanned += len(objects)
            pinned_ids = find_pinned(objects) if page == 1 else set()
            pinned_work_ids.update(pinned_ids)
            page_dates = []
            for entry in objects:
                day = from_timestamp(entry["createtime"]).date()
                if latest is None or day > latest:
                    latest = day
                if not nickname:
                    nickname = (entry.get("contact") or {}).get("nickname") or ""
                is_pinned = str(entry["id"]) in pinned_ids
                if is_pinned:
                    pinned.append({
                        "作品ID": str(entry["id"]),
                        "发布日期": day.isoformat(),
                        "标题": _title(entry),
                        "在日期范围内": in_range(day, start, end),
                    })
                else:
                    page_dates.append(day)
                if in_range(day, start, end) or (is_pinned and include_pinned):
                    selected[str(entry["id"])] = entry
            say(f"第 {page} 页：{len(objects)} 条，范围内累计 {len(selected)} 条")
            if max_results is not None:
                regular_count = sum(1 for work_id in selected if work_id not in pinned_work_ids)
                if regular_count >= max_results:
                    finished = True
                    break
            new_marker = data.get("lastBuffer") or ""
            if not data.get("continueFlag") or not new_marker:
                finished = True
                break
            if new_marker == marker or new_marker in seen_markers:
                # 下一页的位置和之前一样，再翻也是重复，如实标为没翻完
                problem = "接口给的下一页位置重复了，后面的作品没拿到"
                break
            seen_markers.add(new_marker)
            marker = new_marker
            if not objects:
                # 空页但还有下一页：继续翻；连续多页空才放弃
                empty_streak += 1
                if empty_streak >= 3:
                    problem = "连续几页都是空的，后面的作品没拿到"
                    break
                if not continue_fetching(pause):
                    break
                continue
            empty_streak = 0
            if start and page_dates and all(day < start for day in page_dates):
                older_streak += 1
                if older_streak >= 2:
                    finished = True
                    break
            else:
                older_streak = 0
            if not continue_fetching(pause):
                break
        rows = sorted(selected.values(), key=lambda item: int(item.get("createtime") or 0), reverse=True)
        info = {"翻页数": pages, "扫描作品数": scanned, "范围内作品数": len(rows), "已翻完": finished}
        if page_disconnected:
            info["网页已断开"] = True
        info["最新发布日期"] = latest.isoformat() if latest else ""
        info["博主昵称"] = nickname
        info["置顶作品ID"] = sorted(pinned_work_ids)
        if not finished:
            info["提醒"] = (problem or f"翻到第 {max_pages} 页还没结束") + "，结果可能不完整。请刷新微信里的博主主页后再试一次"
        outside = [p for p in pinned if not p["在日期范围内"]]
        if outside:
            info["置顶作品"] = outside
            info["置顶已算进来"] = include_pinned
            info["要问用户"] = (
                f"主页有 {len(outside)} 条置顶的作品不在所选日期内。"
                + ("已按用户要求算进来。" if include_pinned else "现在没算进来（按发布日期）。请问用户要不要算进来，要的话加 --include-pinned 再预览一次")
            )
        return rows, info

    # ---- 下载任务 ----

    def list_tasks(self, status=None):
        tasks = []
        page = 1
        while True:
            result = self.get("/api/v1/download_task/list", page=page, page_size=100, status=status)
            data = result.get("data") or {}
            items = data.get("list") or []
            tasks.extend(items)
            total = int(data.get("total") or 0)
            if not items or len(items) < 100 or (total and len(tasks) >= total):
                break
            page += 1
            if page > 1000:
                break
        return tasks

    def task(self, task_id):
        result = self.get("/api/v1/download_task/list", task_id=int(task_id))
        return result.get("data") or {}

    def create_tasks(self, objects):
        result = self.post("/api/v1/download_task/create", {"objects": objects})
        return (result.get("data") or {}).get("tasks") or []

    def start_tasks(self, task_ids):
        if not task_ids:
            return []
        result = self.post("/api/v1/download_task/start", {"task_ids": [int(i) for i in task_ids]})
        return (result.get("data") or {}).get("results") or []

    def start_all_paused(self):
        result = self.post("/api/v1/download_task/start_all", {"status": "paused"})
        return result.get("data") or {}

    def retry_tasks(self, task_ids):
        if not task_ids:
            return []
        result = self.post("/api/v1/download_task/retry", {"task_ids": [int(i) for i in task_ids]})
        return (result.get("data") or {}).get("results") or []


_PINNED_KEYS = ("isTop", "is_top", "topFlag", "stickyTime", "sticky", "isSticky", "topTime")


def find_pinned(objects):
    """找出第一页里的置顶作品。

    接口没有明确的“置顶”字段（至少目前见过的数据里没有），所以按顺序判断：
    主页本来是从新到旧排的，排在前面却比后面某条更早发布的，就是置顶的。
    数据里如果带了 isTop、stickyTime 之类的字段，也一并认作置顶。
    比所有普通作品都新的置顶作品看不出来，但它本来就在最新的范围里，不影响结果。
    """
    pinned = set()
    stamps = [int(e.get("createtime") or 0) for e in objects]
    for index, entry in enumerate(objects):
        later = stamps[index + 1:]
        if later and max(later) > stamps[index]:
            pinned.add(str(entry["id"]))
        extend = entry.get("objectExtend") or {}
        if any(_truthy(entry.get(key)) or _truthy(extend.get(key)) for key in _PINNED_KEYS):
            pinned.add(str(entry["id"]))
    return pinned


def _truthy(value):
    """接口里的标志可能是 "0"、"false" 这样的字符串，不能直接当真。"""
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "null", "none")
    return bool(value)


def _title(entry):
    desc = entry.get("objectDesc") or {}
    for item in desc.get("shortTitle") or []:
        text = item.get("shortTitle") if isinstance(item, dict) else item
        if text:
            return str(text)
    return (desc.get("description") or "").split("\n", 1)[0][:40]


def task_status_text(task):
    value = task.get("status")
    try:
        return TASK_STATUS.get(int(value), str(value))
    except (TypeError, ValueError):
        return str(value)


def task_status_code(task):
    try:
        return int(task.get("status"))
    except (TypeError, ValueError):
        return -1


def task_mentions_work(task, work_id):
    """下载任务是否属于某条作品：在任务的 ID 类字段里找完整作品 ID。"""
    pattern = re.compile(r"(?<!\d)" + re.escape(str(work_id)) + r"(?!\d)")
    for key in ["unique_id", "content_id", "config_json", "metadata_json", "source_url", "name"]:
        value = task.get(key)
        if value and pattern.search(str(value)):
            return True
    return False


def task_files(task):
    files = task.get("files") or task.get("resources") or []
    paths = []
    for item in files:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").lower()
        path = item.get("file_path") or ""
        if path and (kind in ("", "video", "file") or path.lower().endswith(".mp4")):
            paths.append(path)
    return paths
