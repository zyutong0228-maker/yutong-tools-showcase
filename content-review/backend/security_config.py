import os
from urllib.parse import urlparse


def env_flag(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


LAN_MODE = env_flag("APP_LAN_MODE")
AUTH_ENABLED = env_flag("AUTH_ENABLED")
DEFAULT_HOST = "0.0.0.0" if LAN_MODE else "127.0.0.1"
APP_HOST = os.environ.get("APP_HOST", DEFAULT_HOST).strip() or DEFAULT_HOST
DEFAULT_LOCAL_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")


def _is_loopback_host(host):
    return host in {"127.0.0.1", "localhost", "::1"}


def get_allowed_origins():
    configured = os.environ.get("APP_ALLOWED_ORIGINS", "")
    if LAN_MODE and not AUTH_ENABLED:
        raise RuntimeError("局域网模式必须开启认证，请设置 AUTH_ENABLED=true")
    if configured:
        origins = tuple(item.strip().rstrip("/") for item in configured.split(",") if item.strip())
    else:
        origins = DEFAULT_LOCAL_ORIGINS
    for origin in origins:
        parsed = urlparse(origin)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or origin == "*":
            raise RuntimeError("APP_ALLOWED_ORIGINS 包含无效来源，请填写完整的 http 或 https 地址")
    if LAN_MODE and not configured:
        raise RuntimeError("局域网模式必须显式配置 APP_ALLOWED_ORIGINS")
    return origins


def validate_runtime_security(app_password="", default_dev_password="fanpan123"):
    if not LAN_MODE and not _is_loopback_host(APP_HOST):
        raise RuntimeError("本机模式只允许绑定 127.0.0.1；如需共享，请显式开启 APP_LAN_MODE")
    if LAN_MODE:
        if not AUTH_ENABLED:
            raise RuntimeError("局域网模式必须开启认证，请设置 AUTH_ENABLED=true")
        if not app_password or app_password == default_dev_password:
            raise RuntimeError("局域网模式必须配置独立的 APP_PASSWORD")
    return APP_HOST
