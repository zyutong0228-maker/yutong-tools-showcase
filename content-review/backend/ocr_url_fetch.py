"""
图片 URL 下载与校验工具（P1.9-C1）

用于后端根据油猴输出的图片 URL 批量下载并 OCR。
"""

import ipaddress
import logging
import os
import socket
import tempfile
import time
from io import BytesIO
from urllib.parse import urlsplit

import httpx

from safe_image_fetch import SafeImageError, fetch_image as safe_fetch_image, validate_url as validate_safe_url

# 小红书图片 CDN 的最小允许后缀，边界匹配由 safe_image_fetch 统一处理。
_ALLOWED_DOMAINS = {"xhscdn.com"}
_FAKE_IP_NETWORK = ipaddress.ip_network("198.18.0.0/15")
_DOH_ENDPOINT = "https://cloudflare-dns.com/dns-query"
_DOH_TIMEOUT_SECONDS = 5
logger = logging.getLogger(__name__)


def _resolve_via_doh(hostname, port, type=socket.SOCK_STREAM):
    records = []
    try:
        for record_type, family in (("A", socket.AF_INET), ("AAAA", socket.AF_INET6)):
            response = httpx.get(
                _DOH_ENDPOINT,
                params={"name": hostname, "type": record_type},
                headers={"Accept": "application/dns-json"},
                timeout=_DOH_TIMEOUT_SECONDS,
                follow_redirects=False,
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("Status") != 0:
                continue
            for answer in payload.get("Answer", []):
                try:
                    address = ipaddress.ip_address(answer.get("data", ""))
                except ValueError:
                    continue
                if address.version == 4 and family == socket.AF_INET:
                    records.append((family, type, socket.IPPROTO_TCP, "", (address.compressed, port)))
                elif address.version == 6 and family == socket.AF_INET6:
                    records.append((family, type, socket.IPPROTO_TCP, "", (address.compressed, port, 0, 0)))
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise socket.gaierror("DoH lookup failed") from exc
    if not records:
        raise socket.gaierror("DoH returned no address records")
    return records


def resolve_image_host(
    hostname,
    port,
    type=socket.SOCK_STREAM,
    *,
    system_resolver=socket.getaddrinfo,
    doh_resolver=_resolve_via_doh,
):
    records = system_resolver(hostname, port, type=type)
    addresses = []
    for record in records:
        try:
            addresses.append(ipaddress.ip_address(record[4][0]))
        except (ValueError, IndexError, TypeError):
            return records
    if addresses and all(address in _FAKE_IP_NETWORK for address in addresses):
        logger.info("image_dns_fallback hostname=%s stage=fake_ip_detected", hostname)
        return doh_resolver(hostname, port, type=type)
    return records

# ── URL 校验 ──


def validate_image_url(url, resolver=resolve_image_host, include_code=False):
    """
    校验图片 URL 是否安全合法。
    返回 (is_valid: bool, normalized_url: str, error_msg: str)
    """
    try:
        validate_safe_url(
            url,
            resolver=resolver,
            allowed_domains=_ALLOWED_DOMAINS,
            allowed_schemes={"https"},
        )
        result = (True, str(url).strip(), "")
        return (*result, None) if include_code else result
    except SafeImageError as exc:
        result = (False, "", exc.public_message)
        return (*result, exc.code) if include_code else result


# ── 图片下载 ──


def fetch_image(url, normalized_url=None, resolver=resolve_image_host, include_code=False):
    """
    下载图片并返回 bytes。
    返回 (image_bytes, meta_dict, error_msg)
    meta_dict: {"status": int, "content_type": str, "content_length": int, "content_type_missing": bool}
    """
    if normalized_url:
        url = normalized_url

    meta = {"status": None, "content_type": None, "content_length": 0, "content_type_missing": False}
    try:
        data, fetched_meta = safe_fetch_image(
            url,
            allowed_domains=_ALLOWED_DOMAINS,
            allowed_schemes={"https"},
            resolver=resolver,
        )
        meta.update(fetched_meta)
        meta["status"] = 200
        result = (data, meta, "")
        return (*result, None) if include_code else result
    except SafeImageError as exc:
        result = (None, meta, exc.public_message)
        return (*result, exc.code) if include_code else result


# ── 批量 OCR ──


def _get_image_dimensions(image_bytes):
    """获取图片尺寸，返回 (width, height) 或 (None, None)"""
    try:
        from PIL import Image
        img = Image.open(BytesIO(image_bytes))
        return img.size[0], img.size[1]
    except Exception:
        return None, None


def process_url_batch(urls, labels=None):
    """
    批量处理图片 URL：下载 + OCR。
    返回 {"total": int, "succeeded": int, "failed": int, "results": [...]}
    """
    import ocr_extract

    if labels is None:
        labels = []

    # 自动生成 labels
    auto_labels = []
    for i in range(len(urls)):
        if i == 0:
            auto_labels.append("封面")
        else:
            auto_labels.append(f"图片{i + 1}")

    results = []
    succeeded = 0
    failed = 0

    ocr_available = ocr_extract.is_ocr_available()

    for idx, url in enumerate(urls):
        label = labels[idx] if idx < len(labels) else auto_labels[idx]
        start_time = time.time()

        item = {
            "index": idx,
            "label": label,
            "url": url,
            "status": "pending",
            "text": "",
            "char_count": 0,
            "error": None,
            "error_code": None,
            "elapsed_ms": 0,
            "http_status": None,
            "content_type": None,
            "content_length": 0,
            "content_type_missing": False,
        }

        # 1. URL 校验
        is_valid, normalized_url, err_msg, error_code = validate_image_url(url, include_code=True)
        if not is_valid:
            item["status"] = "failed"
            item["error"] = err_msg
            item["error_code"] = error_code
            logger.warning(
                "image_ocr_failed hostname=%s stage=%s",
                urlsplit(str(url or "")).hostname or "invalid",
                error_code or "validation_failed",
            )
            item["elapsed_ms"] = round((time.time() - start_time) * 1000, 1)
            failed += 1
            results.append(item)
            continue

        # 2. 下载图片
        image_bytes, meta, dl_error, error_code = fetch_image(
            url,
            normalized_url,
            include_code=True,
        )
        item["http_status"] = meta.get("status")
        item["content_type"] = meta.get("content_type")
        item["content_length"] = meta.get("content_length", 0)
        item["content_type_missing"] = meta.get("content_type_missing", False)

        if dl_error:
            item["status"] = "failed"
            item["error"] = dl_error
            item["error_code"] = error_code
            logger.warning(
                "image_ocr_failed hostname=%s stage=%s",
                urlsplit(str(url or "")).hostname or "invalid",
                error_code or "download_failed",
            )
            item["elapsed_ms"] = round((time.time() - start_time) * 1000, 1)
            failed += 1
            results.append(item)
            continue

        # 3. 图片尺寸检查——跳过明显不是正文的小图标
        width, height = _get_image_dimensions(image_bytes)
        if width is not None and height is not None:
            # 两边都小于 80px 才视为小图标（如 48x48 头像/图标）
            # 198x60 的横幅/按钮保留，因为宽度足够可能包含文字
            if width < 80 and height < 80:
                item["status"] = "skipped"
                item["error"] = f"图片尺寸过小({width}x{height})，可能不是正文图片"
                item["error_code"] = "image_too_small"
                item["elapsed_ms"] = round((time.time() - start_time) * 1000, 1)
                results.append(item)
                continue

        # 4. OCR
        if not ocr_available:
            item["status"] = "failed"
            item["error"] = "OCR 不可用（非 macOS 或缺少 Vision 框架）"
            item["error_code"] = "ocr_unavailable"
            item["elapsed_ms"] = round((time.time() - start_time) * 1000, 1)
            failed += 1
            results.append(item)
            continue

        try:
            texts, ocr_err = ocr_extract.extract_text_from_image(image_bytes)
            if ocr_err:
                item["status"] = "failed"
                item["error"] = ocr_err
                item["error_code"] = "ocr_failed"
                item["elapsed_ms"] = round((time.time() - start_time) * 1000, 1)
                failed += 1
                results.append(item)
                continue

            full_text = "\n".join(texts).strip()
            item["text"] = full_text
            item["char_count"] = len(full_text)

            if not full_text:
                item["status"] = "no_text"
                item["error"] = "图片无文字"
                item["error_code"] = "no_text"
                item["elapsed_ms"] = round((time.time() - start_time) * 1000, 1)
                results.append(item)
                continue

            item["status"] = "success"
            item["elapsed_ms"] = round((time.time() - start_time) * 1000, 1)
            succeeded += 1
            results.append(item)

        except Exception:
            logger.exception("OCR from image URL failed")
            item["status"] = "failed"
            item["error"] = "识别失败，请换一张图片重试"
            item["error_code"] = "ocr_failed"
            item["elapsed_ms"] = round((time.time() - start_time) * 1000, 1)
            failed += 1
            results.append(item)
            continue

    return {
        "total": len(urls),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }
