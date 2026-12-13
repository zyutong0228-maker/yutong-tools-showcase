"""抓取账号作品和真实互动数据，写进素材清单。数据抓取和下载都用这里。"""

from . import feeds
from .api import Api
from .manifest import current_counts, editing
from .util import UserError, now, range_label


def resolve_username(username="", account_url=""):
    import urllib.parse

    if username:
        return username.strip()
    if account_url:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(account_url).query)
        value = (query.get("username") or [""])[0].strip()
        if value:
            return value
    raise UserError("需要账号的完整 username（形如 v2_...@finder）。只有昵称时先用 `wxc.py account search` 找，让用户确认是哪一个")


def fetch_into_manifest(folder, username, start, end, nickname="", max_pages=500, api=None, include_pinned=False):
    """拉取范围内作品，更新清单的作品信息和互动数据。

    返回 (原始作品列表, 汇总)。原始作品只在内存里给下载用，不写文件。
    """
    api = api or Api()
    entries, info = api.fetch_feeds(username, start, end, max_pages=max_pages, include_pinned=include_pinned)
    captured = now().isoformat()
    with editing(folder, create=True) as manifest:
        if not nickname and entries:
            nickname = ((entries[0].get("contact") or {}).get("nickname")) or ""
        manifest.bind_account(username, nickname)
        new_count = 0
        for entry in entries:
            normalized = feeds.normalize(entry)
            if normalized["作品ID"] not in manifest.works:
                new_count += 1
            manifest.upsert(normalized)
            manifest.set_counts(normalized["作品ID"], feeds.counts(entry), captured)
            manifest.assign_folder(normalized["作品ID"], feeds.folder_name(manifest.get(normalized["作品ID"])))
        manifest.log("抓取数据", f"{range_label(start, end)}，{len(entries)} 条，新增 {new_count} 条")
        summary = {
            "账号": {"昵称": manifest.data["账号"].get("昵称"), "username": username},
            "范围": range_label(start, end),
            "抓取时间": captured,
            "本次作品数": len(entries),
            "清单新增": new_count,
            "清单总数": len(manifest.works),
            **info,
        }
    return entries, summary


def preview_rows(manifest, ids):
    rows = []
    for wid in ids:
        work = manifest.works[wid]
        data = current_counts(work.get("数据"))
        rows.append({
            "发布日期": work.get("发布日期"),
            "封面标题": work.get("封面标题"),
            "转发": data.get("转发"),
            "点赞": data.get("点赞"),
            "评论": data.get("评论"),
            "红心": data.get("红心"),
            "作品ID": wid,
        })
    return rows
