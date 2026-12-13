import ipaddress
import socket
from io import BytesIO
from urllib.parse import urljoin, urlsplit

import urllib3
from PIL import Image


MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 3
CONNECT_TIMEOUT_SECONDS = 5
READ_TIMEOUT_SECONDS = 10
ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}


class SafeImageError(Exception):
    def __init__(self, code, public_message, diagnostic=""):
        super().__init__(public_message)
        self.code = code
        self.public_message = public_message
        self.diagnostic = diagnostic


def _reject(code, message, diagnostic=""):
    raise SafeImageError(code, message, diagnostic)


def _validation_code(base_code, is_redirect):
    if not is_redirect:
        return base_code
    return {
        "invalid_scheme": "redirect_invalid_scheme",
        "credentials_not_allowed": "redirect_credentials_not_allowed",
        "domain_not_allowed": "redirect_domain_not_allowed",
        "dns_resolution_failed": "redirect_dns_resolution_failed",
        "resolved_to_non_public_ip": "redirect_to_non_public_ip",
    }.get(base_code, base_code)


def _reject_validation(base_code, message, is_redirect, diagnostic=""):
    _reject(_validation_code(base_code, is_redirect), message, diagnostic)


def _is_public_address(address):
    return address.is_global and not address.is_multicast and not address.is_reserved and not address.is_unspecified


def validate_url(
    url,
    resolver=socket.getaddrinfo,
    allowed_domains=None,
    allowed_schemes=None,
    *,
    is_redirect=False,
):
    try:
        parsed = urlsplit(str(url or "").strip())
    except (AttributeError, ValueError):
        _reject("invalid_url", "图片地址无效")
    schemes = allowed_schemes or {"http", "https"}
    if parsed.scheme.lower() not in schemes:
        _reject_validation("invalid_scheme", "图片地址协议不受支持", is_redirect)
    try:
        hostname = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        _reject("invalid_url", "图片地址无效")
    if not hostname:
        _reject("invalid_url", "图片地址无效")
    if parsed.username or parsed.password:
        _reject_validation("credentials_not_allowed", "图片地址不允许包含用户名或密码", is_redirect)
    hostname = parsed.hostname.rstrip(".").lower()
    if hostname == "localhost":
        _reject_validation("resolved_to_non_public_ip", "图片地址不安全", is_redirect)

    literal_address = None
    try:
        literal_address = ipaddress.ip_address(hostname)
    except ValueError:
        pass
    if literal_address is not None and not _is_public_address(literal_address):
        _reject_validation(
            "resolved_to_non_public_ip",
            "图片地址不安全",
            is_redirect,
            f"non-public address: {literal_address.compressed}",
        )

    if allowed_domains and not any(hostname == d or hostname.endswith("." + d) for d in allowed_domains):
        _reject_validation("domain_not_allowed", "图片地址不在允许范围内", is_redirect)
    try:
        records = resolver(hostname, port, type=socket.SOCK_STREAM)
    except Exception as exc:
        _reject_validation("dns_resolution_failed", "图片地址解析失败", is_redirect, type(exc).__name__)
    addresses = []
    for record in records:
        address = record[4][0]
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            _reject_validation("dns_resolution_failed", "图片地址解析失败", is_redirect, "invalid resolver address")
        if not _is_public_address(ip):
            _reject_validation(
                "resolved_to_non_public_ip",
                "图片地址不安全",
                is_redirect,
                f"non-public address: {ip.compressed}",
            )
        addresses.append(ip.compressed)
    if not addresses:
        _reject_validation("dns_resolution_failed", "图片地址解析失败", is_redirect)
    return parsed, addresses[0]


def _open_pinned(parsed, address, headers):
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    timeout = urllib3.Timeout(connect=CONNECT_TIMEOUT_SECONDS, read=READ_TIMEOUT_SECONDS)
    pool_cls = urllib3.HTTPSConnectionPool if parsed.scheme == "https" else urllib3.HTTPConnectionPool
    kwargs = {"port": port, "timeout": timeout, "maxsize": 1, "block": True}
    if parsed.scheme == "https":
        kwargs.update({"server_hostname": parsed.hostname, "assert_hostname": parsed.hostname})
    pool = pool_cls(address, **kwargs)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    request_headers = dict(headers or {})
    request_headers["Host"] = parsed.netloc
    return pool, pool.request("GET", path, headers=request_headers, redirect=False, preload_content=False)


def fetch_image(
    url,
    *,
    allowed_domains=None,
    allowed_schemes=None,
    resolver=socket.getaddrinfo,
    opener=_open_pinned,
):
    current = url
    headers = {"User-Agent": "FupanImageFetcher/1.0", "Accept": "image/*"}
    for redirect_count in range(MAX_REDIRECTS + 1):
        parsed, address = validate_url(
            current,
            resolver=resolver,
            allowed_domains=allowed_domains,
            allowed_schemes=allowed_schemes,
            is_redirect=redirect_count > 0,
        )
        pool = response = None
        try:
            pool, response = opener(parsed, address, headers)
            if response.status in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location")
                if not location:
                    _reject("network_error", "图片下载失败", "redirect without location")
                if redirect_count >= MAX_REDIRECTS:
                    _reject("too_many_redirects", "图片重定向次数过多")
                current = urljoin(current, location)
                continue
            if response.status != 200:
                _reject("network_error", "图片下载失败", f"HTTP {response.status}")
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type not in ALLOWED_CONTENT_TYPES:
                _reject("invalid_content_type", "文件不是有效图片", f"content-type: {content_type}")
            length = response.headers.get("Content-Length")
            if length:
                try:
                    if int(length) > MAX_IMAGE_BYTES:
                        _reject("response_too_large", "图片过大")
                except ValueError:
                    _reject("network_error", "图片下载失败", "invalid content-length")
            chunks = []
            total = 0
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_IMAGE_BYTES:
                    _reject("response_too_large", "图片过大")
                chunks.append(chunk)
            data = b"".join(chunks)
            try:
                with Image.open(BytesIO(data)) as image:
                    image.verify()
            except Exception as exc:
                _reject("invalid_image_format", "文件不是有效图片", type(exc).__name__)
            return data, {"content_type": content_type, "content_length": total, "final_url": current}
        except SafeImageError:
            raise
        except (TimeoutError, socket.timeout, urllib3.exceptions.TimeoutError) as exc:
            _reject("request_timeout", "图片下载超时", type(exc).__name__)
        except Exception as exc:
            _reject("network_error", "图片下载失败", type(exc).__name__)
        finally:
            if response is not None:
                response.release_conn()
            if pool is not None:
                pool.close()
    _reject("too_many_redirects", "图片重定向次数过多")
