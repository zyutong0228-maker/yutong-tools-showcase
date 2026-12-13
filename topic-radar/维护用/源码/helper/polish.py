"""DeepSeek 成品稿整理：支持本机个人密钥直连或公司内网受认证代调，本机脱敏联系方式，逐份落盘不覆盖已有成品稿。"""

import json
import re
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from settings import COMMON, HERE

if str(COMMON) not in sys.path:
    sys.path.insert(0, str(COMMON))

from wxc.manifest import (  # noqa: E402
    DRAFT_CANTONESE,
    DRAFT_MANDARIN,
    PROCESS_DIR,
    PROCESS_FILES,
    RAW_SRT,
    find_output,
    fixed_owner,
    output_path,
    single_video_dir,
)
from wxc.util import UserError, sanitize_contacts, atomic_write_text, scrub  # noqa: E402

PROMPTS_DIR = HERE / "prompts"
DEFAULT_BASE_URL = "https://api.deepseek.com"
TRUSTED_DEEPSEEK_HOSTS = frozenset({"api.deepseek.com"})
DEFAULT_MODEL = "deepseek-flash"
REVIEW_TXT = "需人工核对.txt"
MAX_RAW_CHARS = 18000
MAX_SRT_CHARS = 8000

LANG_SPECS = {
    "mandarin": ("普通话稿", DRAFT_MANDARIN, "mandarin.md"),
    "cantonese": ("粤语逐字稿", DRAFT_CANTONESE, "cantonese.md"),
}

class PolishError(UserError):
    def __init__(self, error_code, message, *, stop_batch=False, partial_files=None):
        super().__init__(message)
        self.error_code = str(error_code or "deepseek_error")
        self.stop_batch = bool(stop_batch)
        self.partial_files = dict(partial_files or {})


def load_prompt(lang):
    spec = LANG_SPECS.get(lang)
    if not spec:
        raise UserError("不支持的成品稿语言。")
    path = PROMPTS_DIR / spec[2]
    if not path.is_file():
        raise UserError(f"缺少提示词文件：{spec[2]}")
    return path.read_text(encoding="utf-8").strip()


def validate_deepseek_base_url(base_url):
    """直连 DeepSeek 时只允许通过 HTTPS 访问官方受信任域名，防止个人密钥被发往未受信任地址。"""
    raw = str(base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    parts = urlsplit(raw)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or host not in TRUSTED_DEEPSEEK_HOSTS or parts.username or parts.password:
        raise PolishError(
            "deepseek_auth",
            "DeepSeek 接口地址不受信任，仅允许通过 HTTPS 访问官方 api.deepseek.com。",
            stop_batch=True,
        )
    return raw


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止带密钥/凭证的请求自动跟随 3xx 跳转，防止授权头被转发到其他域名或明文 HTTP。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "Redirect blocked for credentialed request",
            headers,
            fp,
        )


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _open_no_redirect(req, *, timeout):
    return _NO_REDIRECT_OPENER.open(req, timeout=timeout)


def check_lan_proxy(asset_base_url, lan_token, *, timeout=2.5):
    """检查公司内网代调接口是否可用（仅允许受信任 HTTPS + 本机独立授权凭证，禁止跳转）。"""
    base = str(asset_base_url or "").strip().rstrip("/")
    token = str(lan_token or "").strip()
    if not base:
        return None, "不在公司网络，先出原始识别稿"
    parts = urlsplit(base)
    if not parts.hostname:
        return None, "不在公司网络，先出原始识别稿"
    if parts.scheme != "https":
        return None, "公司内网代调需要 HTTPS 加密连接，当前先出原始识别稿"
    if not token:
        return None, "本机未配置公司内网代调授权，先出原始识别稿"
    req = urllib.request.Request(
        f"{base}/api/polish/status",
        headers={
            "X-WXC-Helper": "1",
            "Authorization": f"Bearer {token}",
            "User-Agent": "wxc-workbench-helper",
        },
        method="GET",
    )
    try:
        with _open_no_redirect(req, timeout=timeout) as resp:
            data = json.loads(resp.read(16384).decode("utf-8"))
    except urllib.error.HTTPError as err:
        if err.code in (301, 302, 303, 307, 308):
            return None, "公司内网代调返回了跳转响应，为保护凭证已拒绝连接；先出原始识别稿"
        if err.code == 404:
            return None, "公司下载页尚未配置 AI 密钥，先出原始识别稿"
        if err.code in (401, 403):
            return None, "公司内网助手认证未通过，请重新下载最新启动包；先出原始识别稿"
        return None, "不在公司网络，先出原始识别稿"
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, ValueError):
        return None, "不在公司网络，先出原始识别稿"

    if not isinstance(data, dict) or not data.get("available"):
        return None, "公司下载页尚未配置 AI 密钥，先出原始识别稿"
    return {
        "mode": "proxy",
        "proxy_url": f"{base}/api/polish",
        "proxy_token": token,
        "model": str(data.get("model") or "").strip(),
    }, ""


def _clean_secret(text, secret):
    msg = scrub(text)
    if secret and secret in msg:
        msg = msg.replace(secret, "[已隐藏]")
    return msg


def _classify_http_error(code, body_text, secret):
    lower = str(body_text or "").lower()
    if code == 402 or "insufficient" in lower or "balance" in lower or "余额" in lower:
        return PolishError(
            "deepseek_balance",
            "DeepSeek 余额不足，已暂停本批整理，请联系维护的人。",
            stop_batch=True,
        )
    if code in (401, 403) or "invalid_api_key" in lower or "authentication" in lower or "unauthorized" in lower:
        return PolishError(
            "deepseek_auth",
            "DeepSeek 密钥失效，已暂停本批整理，请联系维护的人。",
            stop_batch=True,
        )
    detail = _clean_secret(body_text[:200] if body_text else f"HTTP {code}", secret)
    return PolishError(
        "deepseek_error",
        f"DeepSeek 接口返回异常（{code}）：{detail}，原始识别稿仍可正常打开。",
        stop_batch=False,
    )


def _default_requester(url, headers, payload, timeout):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with _open_no_redirect(req, timeout=timeout) as resp:
            raw = resp.read(2 * 1024 * 1024).decode("utf-8")
            return resp.status, json.loads(raw)
    except urllib.error.HTTPError as err:
        if err.code in (301, 302, 303, 307, 308):
            raise PolishError(
                "deepseek_auth",
                "接口返回了跳转响应，为保护密钥已拒绝跟随跳转。",
                stop_batch=True,
            ) from err
        raise


def _extract_choice_content(data):
    """安全解析 DeepSeek 返回正文；任何结构异常都转为单条整理失败，绝不抛 AttributeError/TypeError。"""
    if not isinstance(data, dict):
        raise PolishError("deepseek_error", "DeepSeek 返回格式异常，原始识别稿仍可正常打开。", stop_batch=False)
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise PolishError("deepseek_error", "DeepSeek 返回格式异常，原始识别稿仍可正常打开。", stop_batch=False)
    first = choices[0]
    if not isinstance(first, dict):
        raise PolishError("deepseek_error", "DeepSeek 返回格式异常，原始识别稿仍可正常打开。", stop_batch=False)
    finish_reason = str(first.get("finish_reason") or "").strip().lower()
    if finish_reason in ("length", "max_tokens"):
        raise PolishError(
            "deepseek_truncated",
            "DeepSeek 输出达到长度上限，文稿未生成完整，未保存为成品稿；原始识别稿仍可正常打开。",
            stop_batch=False,
        )
    msg = first.get("message")
    if not isinstance(msg, dict):
        raise PolishError("deepseek_error", "DeepSeek 返回格式异常，原始识别稿仍可正常打开。", stop_batch=False)
    raw_content = msg.get("content")
    if not isinstance(raw_content, str):
        raise PolishError("deepseek_error", "DeepSeek 返回格式异常，原始识别稿仍可正常打开。", stop_batch=False)
    content = raw_content.strip()
    if not content:
        raise PolishError("deepseek_error", "DeepSeek 未返回正文内容，请重试；原始识别稿仍可正常打开。", stop_batch=False)
    return content


def call_deepseek(api_key, base_url, model, system_prompt, user_prompt, *, timeout=90, requester=None):
    key = str(api_key or "").strip()
    if not key:
        raise PolishError("deepseek_auth", "DeepSeek 密钥为空，请联系维护的人。", stop_batch=True)
    safe_base = validate_deepseek_base_url(base_url)
    url = f"{safe_base}/chat/completions"
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "User-Agent": "wxc-workbench-helper",
    }
    payload = {
        "model": str(model or DEFAULT_MODEL).strip() or DEFAULT_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
    }
    fn = requester or _default_requester
    try:
        status, data = fn(url, headers, payload, timeout)
    except PolishError:
        raise
    except urllib.error.HTTPError as err:
        err_body = ""
        try:
            err_body = err.read(4096).decode("utf-8", errors="replace")
        except Exception:
            pass
        raise _classify_http_error(err.code, err_body, key) from err
    except (TimeoutError, socket.timeout) as err:
        raise PolishError(
            "deepseek_timeout",
            "DeepSeek 整理超时，可稍后点击重试；原始识别稿仍可正常打开。",
            stop_batch=False,
        ) from err
    except (urllib.error.URLError, OSError, ValueError, TypeError) as err:
        if isinstance(getattr(err, "reason", None), (TimeoutError, socket.timeout)):
            raise PolishError(
                "deepseek_timeout",
                "DeepSeek 整理超时，可稍后点击重试；原始识别稿仍可正常打开。",
                stop_batch=False,
            ) from err
        raise PolishError(
            "deepseek_error",
            f"DeepSeek 网络请求失败（{_clean_secret(err, key)}），原始识别稿仍可正常打开。",
            stop_batch=False,
        ) from err

    if status != 200:
        raise _classify_http_error(status, json.dumps(data, ensure_ascii=False) if isinstance(data, dict) else str(data), key)
    return _extract_choice_content(data)


def call_lan_proxy(proxy_url, proxy_token, lang, user_prompt, *, timeout=95, requester=None):
    """经公司 Mac 受认证 HTTPS 代调接口整理文稿（公司 Mac 持有密钥并调用 DeepSeek，助手不接触密钥）。"""
    parts = urlsplit(str(proxy_url or "").strip())
    if parts.scheme != "https" or not parts.hostname:
        raise PolishError("deepseek_auth", "公司内网代调仅允许通过受信任的 HTTPS 连接。", stop_batch=True)
    token = str(proxy_token or "").strip()
    if not token:
        raise PolishError("deepseek_auth", "本机未配置公司内网代调授权。", stop_batch=True)
    headers = {
        "Authorization": f"Bearer {token}",
        "X-WXC-Helper": "1",
        "Content-Type": "application/json",
        "User-Agent": "wxc-workbench-helper",
    }
    payload = {"lang": lang, "userPrompt": user_prompt}
    fn = requester or _default_requester
    try:
        status, data = fn(proxy_url, headers, payload, timeout)
    except PolishError:
        raise
    except urllib.error.HTTPError as err:
        err_body = ""
        try:
            err_body = err.read(4096).decode("utf-8", errors="replace")
        except Exception:
            pass
        try:
            parsed = json.loads(err_body) if err_body else {}
        except ValueError:
            parsed = {}
        if isinstance(parsed, dict) and parsed.get("errorCode"):
            raise PolishError(
                parsed["errorCode"],
                str(parsed.get("error") or "公司内网代调 DeepSeek 失败，原始识别稿仍可正常打开。"),
                stop_batch=bool(parsed.get("stopBatch")),
            ) from err
        if err.code in (401, 403):
            raise PolishError(
                "deepseek_auth",
                "公司内网助手认证未通过，请重新下载最新启动包。",
                stop_batch=True,
            ) from err
        raise _classify_http_error(err.code, err_body, token) from err
    except (TimeoutError, socket.timeout) as err:
        raise PolishError(
            "deepseek_timeout",
            "DeepSeek 整理超时，可稍后点击重试；原始识别稿仍可正常打开。",
            stop_batch=False,
        ) from err
    except (urllib.error.URLError, OSError, ValueError, TypeError) as err:
        if isinstance(getattr(err, "reason", None), (TimeoutError, socket.timeout)):
            raise PolishError(
                "deepseek_timeout",
                "DeepSeek 整理超时，可稍后点击重试；原始识别稿仍可正常打开。",
                stop_batch=False,
            ) from err
        raise PolishError(
            "deepseek_error",
            f"连接公司内网整理服务失败（{_clean_secret(err, token)}），原始识别稿仍可正常打开。",
            stop_batch=False,
        ) from err

    if status != 200:
        if isinstance(data, dict) and data.get("errorCode"):
            raise PolishError(
                data["errorCode"],
                str(data.get("error") or "公司内网代调 DeepSeek 失败，原始识别稿仍可正常打开。"),
                stop_batch=bool(data.get("stopBatch")),
            )
        raise _classify_http_error(status, json.dumps(data, ensure_ascii=False) if isinstance(data, dict) else str(data), token)
    if not isinstance(data, dict) or not isinstance(data.get("content"), str) or not data["content"].strip():
        raise PolishError("deepseek_error", "公司内网整理服务返回格式异常，原始识别稿仍可正常打开。", stop_batch=False)
    return data["content"].strip()


def parse_polish_output(text):
    """拆分【成品稿】与【需人工核对】；未带标记时全部视为成品稿正文。"""
    raw = str(text or "").strip()
    if not raw:
        return "", ""
    review = ""
    script = raw
    m_rev = re.search(r"【\s*需人工核对\s*】", raw)
    if m_rev:
        script = raw[:m_rev.start()].strip()
        review = raw[m_rev.end():].strip()
    script = re.sub(r"^\s*【\s*成品稿\s*】\s*", "", script).strip()
    if review in ("无", "无。", "暂无", "暂无。", "（无）", "(无)", "没有", "没有。"):
        review = ""
    return script, review


def _build_user_message(raw_text, desc_text, srt_text=""):
    clean_raw = sanitize_contacts(raw_text)
    clean_desc = sanitize_contacts(desc_text)
    clean_srt = sanitize_contacts(srt_text)
    parts = []
    if clean_desc:
        parts.append(f"【视频描述（仅供参考校名与话题，不要照抄未口播的内容）】\n{clean_desc[:1500]}")
    parts.append(f"【原始识别稿】\n{clean_raw[:MAX_RAW_CHARS]}")
    if clean_srt:
        parts.append(f"【字幕时间参考（用于标出拿不准片段的开始时间）】\n{clean_srt[:MAX_SRT_CHARS]}")
    return "\n\n".join(parts)


_SECTION_HEADER_RE = re.compile(r"^【(普通话稿|粤语逐字稿)】\s*$")


def _parse_review_sections(text):
    """解析 需人工核对.txt 中按稿型分段的核对项，兼容无分段标题的旧文件。"""
    sections = {}
    other_lines = []
    current = None
    for line in str(text or "").splitlines():
        m = _SECTION_HEADER_RE.match(line.strip())
        if m:
            current = m.group(1)
            sections.setdefault(current, [])
            continue
        if current is None:
            if line.strip():
                other_lines.append(line.rstrip())
        else:
            sections[current].append(line.rstrip())
    cleaned = {k: "\n".join(v).strip() for k, v in sections.items() if "\n".join(v).strip()}
    return cleaned, "\n".join(other_lines).strip()


def _save_review_section(review_target, label, review_part, *, force_overwrite=False):
    """单份成品稿生成后立即合并保存对应核对项，避免另一份失败时丢失已生成核对项。"""
    existing_text = ""
    if review_target.is_file():
        try:
            existing_text = review_target.read_text(encoding="utf-8-sig")
        except OSError:
            existing_text = ""
    sections, other_text = _parse_review_sections(existing_text)
    part = str(review_part or "").strip()
    if part:
        sections[label] = part
    elif force_overwrite:
        sections.pop(label, None)
    else:
        return review_target if (review_target.is_file() and existing_text.strip()) else None

    blocks = []
    if other_text:
        blocks.append(other_text)
    for key in ("普通话稿", "粤语逐字稿"):
        if sections.get(key):
            blocks.append(f"【{key}】\n{sections[key]}")
    combined = "\n\n".join(blocks).strip()
    if combined:
        review_target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(review_target, combined + "\n")
        return review_target
    if force_overwrite and review_target.is_file():
        try:
            review_target.unlink()
        except OSError:
            pass
    return None


def find_existing_file(mp4, filename):
    """查找该视频对应的已有文件（包含 0 字节空文件）；过程文件先找 识别过程/ 再找老位置。"""
    mp4 = Path(mp4)
    dirs = (mp4.parent / PROCESS_DIR, mp4.parent) if filename in PROCESS_FILES else (mp4.parent,)
    owner = fixed_owner(mp4.parent)
    owns_fixed = owner == mp4.name or (owner is None and single_video_dir(mp4))
    for base in dirs:
        if base.is_symlink():
            continue
        for candidate in (base / f"{mp4.stem}-{filename}", base / f"{mp4.stem}_{filename}"):
            if not candidate.is_symlink() and candidate.is_file():
                return candidate
        if owns_fixed:
            fixed = base / filename
            if not fixed.is_symlink() and fixed.is_file():
                return fixed
    return None


def polish_work(mp4_path, raw_txt_path, *, work_meta, draft_lang, api_key="", base_url=DEFAULT_BASE_URL,
                model=DEFAULT_MODEL, proxy_url="", proxy_token="", force_overwrite=False, requester=None):
    """按要求整理单条作品成品稿，本机脱敏联系方式；已有成品稿（含空文件）默认跳过不覆盖；逐份保存成稿与核对项。"""
    mp4 = Path(mp4_path)
    raw_txt = Path(raw_txt_path)
    if not raw_txt.is_file():
        raise UserError("找不到原始识别稿，无法整理成品稿。")
    langs = ["mandarin", "cantonese"] if draft_lang == "both" else (
        [draft_lang] if draft_lang in LANG_SPECS else []
    )
    if not langs:
        return {"files": {}, "skipped": [], "written": [], "review_path": None}

    raw_text = raw_txt.read_text(encoding="utf-8-sig").strip()
    if not raw_text:
        raise UserError("原始识别稿为空，无法整理成品稿。")
    if len(raw_text) > MAX_RAW_CHARS:
        raise PolishError(
            "deepseek_too_long",
            f"原始识别稿共 {len(raw_text)} 字，超出单次整理上限（{MAX_RAW_CHARS} 字），为避免截断漏内容已保留原始识别稿，未生成成品稿。",
            stop_batch=False,
        )
    srt_path = find_existing_file(mp4, RAW_SRT) or find_output(mp4, RAW_SRT)
    srt_text = srt_path.read_text(encoding="utf-8-sig").strip() if (srt_path is not None and srt_path.is_file()) else ""
    desc_text = str((work_meta or {}).get("视频描述") or "").strip()
    user_msg = _build_user_message(raw_text, desc_text, srt_text)

    files = {}
    skipped = []
    written = []
    review_target = find_existing_file(mp4, REVIEW_TXT) or output_path(mp4, REVIEW_TXT)
    review_path = review_target if (review_target.is_file() and review_target.stat().st_size > 0) else None
    if review_path is not None:
        files["需人工核对"] = review_path

    for lang in langs:
        label, filename, _ = LANG_SPECS[lang]
        existing = find_existing_file(mp4, filename)
        if not force_overwrite and existing is not None and existing.is_file():
            files[label] = existing
            skipped.append(label)
            continue
        target = existing if (force_overwrite and existing is not None) else output_path(mp4, filename)
        try:
            if proxy_url:
                reply = call_lan_proxy(proxy_url, proxy_token, lang, user_msg, requester=requester)
            else:
                sys_prompt = load_prompt(lang)
                reply = call_deepseek(
                    api_key, base_url, model, sys_prompt, user_msg, requester=requester,
                )
            script_body, review_part = parse_polish_output(reply)
            if not script_body:
                raise PolishError("deepseek_error", "DeepSeek 返回的成品稿正文为空，请重试。", stop_batch=False)
        except PolishError as err:
            if files:
                err.partial_files = dict(files)
            raise
        atomic_write_text(target, script_body.rstrip() + "\n")
        files[label] = target
        written.append(label)
        saved_review = _save_review_section(review_target, label, review_part, force_overwrite=force_overwrite)
        if saved_review is not None:
            review_path = saved_review
            files["需人工核对"] = saved_review
        elif force_overwrite and not review_target.is_file():
            review_path = None
            files.pop("需人工核对", None)

    return {
        "files": files,
        "skipped": skipped,
        "written": written,
        "review_path": review_path,
    }
