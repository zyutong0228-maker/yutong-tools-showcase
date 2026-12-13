#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统一 AI 调用路由层

所有业务模块通过 run_ai_task() 调用模型，不直接实例化 OpenAI client。
"""

import json
import os
import uuid
from datetime import datetime

from ai_config import get_config
from ai_provider_diagnostics import classify_provider_exception, endpoint_identity

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)
LOG_DIR = os.path.join(PROJECT_ROOT, "data", "logs")
LOG_FILE = os.path.join(LOG_DIR, "ai_calls.jsonl")
PROVIDER_DIAGNOSTIC_PATH_ENV = "WEEKLY_AI_PROVIDER_DIAGNOSTIC_PATH"


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 日志
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def _ensure_log_dir():
    os.makedirs(LOG_DIR, exist_ok=True)


def _write_log(entry: dict):
    """写入轻量日志，不记录敏感信息"""
    _ensure_log_dir()
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _write_provider_diagnostic(entry: dict):
    """Write an opt-in allowlisted provider diagnostic record."""

    path = str(os.environ.get(PROVIDER_DIAGNOSTIC_PATH_ENV) or "").strip()
    if not path:
        return
    try:
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        pass


def _make_log_record(
    task,
    provider,
    model,
    success,
    fallback_used,
    total_tokens,
    error_type,
    finish_reason=None,
    prompt_tokens=0,
    completion_tokens=0,
    response_format_type=None,
):
    record = {
        "time": datetime.now().isoformat(),
        "task": task,
        "provider": provider,
        "model": model,
        "success": success,
        "fallback_used": fallback_used,
        "finish_reason": finish_reason,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "error_type": error_type,
    }
    if response_format_type:
        record["response_format_type"] = response_format_type
    return record


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 核心路由
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def _get_openai_client(base_url, api_key, max_retries=None):
    """创建 OpenAI 兼容客户端"""
    try:
        from openai import OpenAI
    except ImportError:
        raise RuntimeError("未安装 openai 库，请运行：pip install openai")

    if not api_key or api_key.startswith("在这里"):
        raise RuntimeError("API Key 未配置")

    kwargs = {"api_key": api_key, "base_url": base_url}
    if max_retries is not None:
        kwargs["max_retries"] = max_retries
    return OpenAI(**kwargs)


def _build_messages_for_vision(messages, images):
    """
    把普通 messages 和 images 合并成多模态 messages。
    images: [{"name": "a.jpg", "bytes": b"..."}, ...]
    """
    import base64

    if not images:
        return messages

    # 取最后一条 user message 的内容，把图片插在前面
    img_parts = []
    for img in images:
        img_bytes = img.get("bytes")
        name = img.get("name", "image.jpg")
        if not img_bytes:
            continue
        ext = os.path.splitext(name)[1].lower().lstrip(".") or "jpeg"
        if ext == "jpg":
            ext = "jpeg"
        b64 = base64.b64encode(img_bytes).decode("ascii")
        data_url = f"data:image/{ext};base64,{b64}"
        img_parts.append({
            "type": "image_url",
            "image_url": {"url": data_url},
        })

    if not img_parts:
        return messages

    # 构造新的 messages：把图片塞进第一条 user message 的内容里
    new_messages = []
    inserted = False
    for msg in messages:
        if msg.get("role") == "user" and not inserted:
            content = msg.get("content", "")
            if isinstance(content, str):
                new_content = img_parts + [{"type": "text", "text": content}]
            elif isinstance(content, list):
                new_content = img_parts + list(content)
            else:
                new_content = img_parts + [{"type": "text", "text": str(content)}]
            new_messages.append({"role": "user", "content": new_content})
            inserted = True
        else:
            new_messages.append(msg)

    if not inserted:
        # 如果没有 user message，追加一条
        new_messages.append({"role": "user", "content": img_parts})

    return new_messages


def run_ai_task(task_name, messages, temperature=None, max_tokens=None, images=None, response_format=None):
    """
    统一 AI 调用入口。

    参数:
        task_name: 任务名，如 "dashboard_insight", "note_deep_analysis"
        messages: OpenAI 格式消息列表，如 [{"role": "user", "content": "..."}]
        temperature: 可选，覆盖默认温度
        max_tokens: 可选，最大输出 token 数
        images: 可选，图片列表 [{"name": "...", "bytes": b"..."}]
        response_format: 可选，OpenAI 兼容 response_format 参数

    返回:
        {
            "ok": true/false,
            "provider": str,
            "model": str,
            "task": str,
            "content": str,          # AI 返回的文本
            "fallback_used": true/false,
            "usage": {
                "prompt_tokens": int,
                "completion_tokens": int,
                "total_tokens": int,
            }
        }
    """
    cfg = get_config().get_task(task_name)

    # 配置缺失
    if not cfg:
        _write_log(_make_log_record(
            task=task_name,
            provider="",
            model="",
            success=False,
            fallback_used=False,
            total_tokens=0,
            error_type="config_missing",
        ))
        return {
            "ok": False,
            "provider": "",
            "model": "",
            "task": task_name,
            "error": "AI 服务配置不可用",
            "error_type": "config_missing",
            "fallback_used": False,
            "content": "",
        }

    provider = cfg.get("provider", "")
    model = cfg.get("model", "")
    base_url = cfg.get("base_url", "")
    api_key = cfg.get("api_key", "")
    fallback = cfg.get("fallback", "")

    # API Key 未配置
    if not api_key or api_key.startswith("在这里"):
        _write_log(_make_log_record(
            task=task_name,
            provider=provider,
            model=model,
            success=False,
            fallback_used=False,
            total_tokens=0,
            error_type="api_key_missing",
        ))
        return {
            "ok": False,
            "provider": provider,
            "model": model,
            "task": task_name,
            "error": "AI 服务配置不可用",
            "error_type": "api_key_missing",
            "fallback_used": False,
            "content": "",
        }

    # 构造客户端
    try:
        client = _get_openai_client(
            base_url,
            api_key,
            max_retries=0,
        )
    except RuntimeError:
        _write_log(_make_log_record(
            task=task_name,
            provider=provider,
            model=model,
            success=False,
            fallback_used=False,
            total_tokens=0,
            error_type="client_init_failed",
        ))
        return {
            "ok": False,
            "provider": provider,
            "model": model,
            "task": task_name,
            "error": "AI 客户端初始化失败",
            "error_type": "client_init_failed",
            "fallback_used": False,
            "content": "",
        }

    # 构造请求参数
    req_messages = _build_messages_for_vision(messages, images)
    kwargs = {"model": model, "messages": req_messages}
    if temperature is not None:
        kwargs["temperature"] = temperature
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    if response_format is not None:
        kwargs["response_format"] = response_format

    # 超时：长耗时任务给 120 秒，其他给 60 秒
    if task_name in ("note_deep_analysis", "image_understanding", "weekly_optimize"):
        kwargs["timeout"] = 120
    else:
        kwargs["timeout"] = 60

    # 调用模型
    try:
        resp = client.chat.completions.create(**kwargs)
        first_choice = resp.choices[0] if resp.choices else None
        finish_reason = getattr(first_choice, "finish_reason", None) if first_choice else None
        content = first_choice.message.content.strip() if first_choice else ""
        usage = resp.usage
        usage_dict = {
            "prompt_tokens": usage.prompt_tokens if usage else None,
            "completion_tokens": usage.completion_tokens if usage else None,
            "total_tokens": usage.total_tokens if usage else None,
        }

        _write_log(_make_log_record(
            task=task_name,
            provider=provider,
            model=model,
            success=True,
            fallback_used=False,
            finish_reason=finish_reason,
            prompt_tokens=usage_dict["prompt_tokens"],
            completion_tokens=usage_dict["completion_tokens"],
            total_tokens=usage_dict["total_tokens"],
            error_type="",
            response_format_type=response_format.get("type") if isinstance(response_format, dict) else None,
        ))

        return {
            "ok": True,
            "provider": provider,
            "model": model,
            "task": task_name,
            "content": content,
            "finish_reason": finish_reason,
            "fallback_used": False,
            "usage": usage_dict,
        }

    except Exception as e:
        failure = classify_provider_exception(e)
        error_type = failure["error_type"]
        endpoint_host, endpoint_type = endpoint_identity(base_url)
        if task_name == "weekly_optimize":
            _write_provider_diagnostic({
                "event": "weekly_ai_provider_failure",
                "runId": uuid.uuid4().hex[:16],
                "time": datetime.now().isoformat(),
                "provider": provider,
                "model": model,
                "endpointHost": endpoint_host,
                "endpointType": endpoint_type,
                "httpStatus": failure["http_status"],
                "providerErrorCode": failure["provider_error_code"],
                "providerErrorType": failure["provider_error_type"],
                "errorCategory": failure["error_category"],
                "requestId": failure["request_id"],
                "responseReceived": failure["response_received"],
                "responseBodyPresent": failure["response_body_present"],
                "requestReachedProvider": failure["request_reached_provider"],
                "connectionFailed": failure["connection_failed"],
                "timedOut": failure["timed_out"],
                "authenticationFailed": failure["authentication_failed"],
                "quotaFailed": failure["quota_failed"],
                "rateLimited": failure["rate_limited"],
                "modelUnavailable": failure["model_unavailable"],
                "invalidRequest": failure["invalid_request"],
                "providerServerFailed": failure["provider_server_failed"],
                "promptTokens": 0,
                "completionTokens": 0,
                "totalTokens": 0,
                "responseParsingEntered": False,
            })

        _write_log(_make_log_record(
            task=task_name,
            provider=provider,
            model=model,
            success=False,
            fallback_used=False,
            total_tokens=0,
            error_type=error_type,
        ))

        return {
            "ok": False,
            "provider": provider,
            "model": model,
            "task": task_name,
            "error": "AI 调用失败",
            "error_type": error_type,
            "fallback_used": False,
            "content": "",
        }
