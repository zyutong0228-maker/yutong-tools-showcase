#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Redacted provider failure extraction for OpenAI compatible clients."""

import re
from urllib.parse import urlparse


_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")
_MODEL_MARKERS = ("model", "deployment_not_found")
_QUOTA_MARKERS = (
    "quota",
    "insufficient_balance",
    "insufficient_credit",
    "billing",
    "payment_required",
)
_RATE_MARKERS = ("rate_limit", "ratelimit", "too_many_requests")
_AUTH_MARKERS = ("invalid_api_key", "authentication", "unauthorized")
_PERMISSION_MARKERS = ("permission", "forbidden", "access_denied")
_PARAMETER_MARKERS = (
    "invalid_request",
    "invalid_parameter",
    "unsupported_parameter",
    "bad_request",
)


def _safe_token(value):
    text = str(value or "").strip()
    return text if _SAFE_TOKEN.fullmatch(text) else ""


def _nested_error_body(body):
    if not isinstance(body, dict):
        return {}
    nested = body.get("error")
    return nested if isinstance(nested, dict) else body


def _body_field(body, field):
    if not isinstance(body, dict):
        return ""
    nested = _nested_error_body(body)
    return _safe_token(nested.get(field) or body.get(field))


def _status_code(error, response):
    value = getattr(error, "status_code", None)
    if value is None and response is not None:
        value = getattr(response, "status_code", None)
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if 100 <= value <= 599 else None


def _request_id(error, response):
    request_id = _safe_token(getattr(error, "request_id", None))
    if request_id or response is None:
        return request_id
    headers = getattr(response, "headers", None)
    if not headers:
        return ""
    for name in ("x-request-id", "request-id", "x-ds-request-id"):
        request_id = _safe_token(headers.get(name))
        if request_id:
            return request_id
    return ""


def _contains_any(value, markers):
    lowered = str(value or "").lower()
    return any(marker in lowered for marker in markers)


def classify_provider_exception(error):
    """Return a safe category without inspecting the exception message."""

    response = getattr(error, "response", None)
    body = getattr(error, "body", None)
    status_code = _status_code(error, response)
    provider_code = _body_field(body, "code")
    provider_type = _body_field(body, "type")
    identifiers = " ".join((provider_code, provider_type)).lower()
    exception_name = type(error).__name__.lower()

    timed_out = "timeout" in exception_name or status_code == 408
    connection_failed = (
        "connection" in exception_name
        or "connecterror" in exception_name
    )

    if timed_out:
        category = "timeout"
        error_type = "provider_timeout"
    elif connection_failed:
        category = "network"
        error_type = "provider_connection"
    elif status_code == 402 or _contains_any(identifiers, _QUOTA_MARKERS):
        category = "quota"
        error_type = "provider_quota"
    elif status_code == 429 or _contains_any(identifiers, _RATE_MARKERS):
        category = "rate_limit"
        error_type = "provider_rate_limit"
    elif _contains_any(identifiers, _MODEL_MARKERS):
        category = "model_unavailable"
        error_type = "provider_model_unavailable"
    elif status_code == 401 or _contains_any(identifiers, _AUTH_MARKERS):
        category = "authentication"
        error_type = "provider_auth"
    elif status_code == 403 or _contains_any(identifiers, _PERMISSION_MARKERS):
        category = "permission"
        error_type = "provider_permission"
    elif status_code == 404:
        category = "model_unavailable"
        error_type = "provider_model_unavailable"
    elif status_code in (400, 422) or _contains_any(identifiers, _PARAMETER_MARKERS):
        category = "invalid_request"
        error_type = "provider_invalid_request"
    elif status_code is not None and 500 <= status_code <= 599:
        category = "provider_server"
        error_type = "provider_server_error"
    else:
        category = "unknown_call"
        error_type = "provider_api_error"

    response_received = response is not None or status_code is not None
    try:
        response_content = getattr(response, "content", b"") if response is not None else b""
    except Exception:
        response_content = b""
    response_body_present = body not in (None, "", {}, []) or bool(response_content)

    return {
        "error_type": error_type,
        "error_category": category,
        "http_status": status_code,
        "provider_error_code": provider_code,
        "provider_error_type": provider_type,
        "request_id": _request_id(error, response),
        "response_received": response_received,
        "response_body_present": response_body_present,
        "request_reached_provider": response_received,
        "connection_failed": connection_failed,
        "timed_out": timed_out,
        "authentication_failed": category == "authentication",
        "quota_failed": category == "quota",
        "rate_limited": category == "rate_limit",
        "model_unavailable": category == "model_unavailable",
        "invalid_request": category == "invalid_request",
        "provider_server_failed": category == "provider_server",
    }


def endpoint_identity(base_url):
    parsed = urlparse(str(base_url or ""))
    host = _safe_token(parsed.hostname)
    endpoint_type = "openai_compatible_https" if parsed.scheme == "https" else "other"
    return host, endpoint_type
