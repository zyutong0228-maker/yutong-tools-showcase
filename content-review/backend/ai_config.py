#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 模型配置读取层

优先级（高 → 低）：
1. 环境变量（覆盖一切）
2. backend/ai_config.json
3. backend/ai_config.example.json
4. 旧 accounts_config.json（临时兼容）
"""

import json
import os
import re
import shlex
from pathlib import Path

# 路径以 backend 目录为基准
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)

_CONFIG_JSON = os.path.join(BASE_DIR, "ai_config.json")
_CONFIG_EXAMPLE = os.path.join(BASE_DIR, "ai_config.example.json")
_CONFIG_LEGACY_LOCAL = os.path.join(BASE_DIR, "accounts_config.json")
_CONFIG_LEGACY_PARENT = os.path.join(PROJECT_ROOT, "复盘神器", "accounts_config.json")
_CONFIG_LEGACY_OLDPROJECT = os.path.join(
    PROJECT_ROOT, os.pardir, "Claude code_test", "小红书矩阵", "accounts_config.json"
)

_LOCAL_AI_ENV_KEYS = {
    "DEEPSEEK_API_KEY",
    "KIMI_API_KEY",
    "MOONSHOT_API_KEY",
    "OPENAI_API_KEY",
}
_SHELL_EXPANSION_MARKERS = ("$(", "${", "`")


def load_local_ai_env(env_path=None):
    """由服务启动入口安全加载本地 AI 凭据，不执行 shell 内容。"""

    path = Path(env_path) if env_path is not None else Path.home() / ".fupan_env"
    if not path.is_file():
        return set()

    loaded = set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return loaded

    assignment = re.compile(
        r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$"
    )
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = assignment.match(stripped)
        if not match:
            continue
        key, raw_value = match.groups()
        if key not in _LOCAL_AI_ENV_KEYS or key in os.environ:
            continue
        if any(marker in raw_value for marker in _SHELL_EXPANSION_MARKERS):
            continue
        try:
            parts = shlex.split(raw_value, comments=True, posix=True)
        except ValueError:
            continue
        if len(parts) != 1 or not parts[0]:
            continue
        os.environ[key] = parts[0]
        loaded.add(key)
    return loaded


class AIConfig:
    """统一 AI 配置对象，所有业务代码通过此对象读取配置"""

    def __init__(self):
        self._raw = self._load_config()
        self.providers = self._raw.get("providers", {})
        self.tasks = self._raw.get("tasks", {})

    def _load_config(self):
        """按优先级加载配置"""
        # 1. 尝试 ai_config.json
        if os.path.exists(_CONFIG_JSON):
            try:
                with open(_CONFIG_JSON, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass

        # 2. 回退到 ai_config.example.json
        if os.path.exists(_CONFIG_EXAMPLE):
            try:
                with open(_CONFIG_EXAMPLE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass

        # 3. 临时兼容：旧 accounts_config.json
        for legacy in (_CONFIG_LEGACY_LOCAL, _CONFIG_LEGACY_PARENT, _CONFIG_LEGACY_OLDPROJECT):
            if os.path.exists(legacy):
                try:
                    with open(legacy, "r", encoding="utf-8") as f:
                        old = json.load(f)
                    return self._migrate_legacy(old)
                except Exception:
                    pass

        # 兜底：空结构
        return {"providers": {}, "tasks": {}}

    def _migrate_legacy(self, old):
        """把旧 accounts_config.json 迁移为新结构"""
        key = old.get("api_key", "")
        base = old.get("api_base", "https://api.moonshot.cn/v1")
        provider = "kimi" if "moonshot" in base else "deepseek"

        return {
            "providers": {
                provider: {
                    "base_url": base,
                    "api_key": key,
                }
            },
            "tasks": {
                "dashboard_insight": {
                    "provider": provider,
                    "model": old.get("model", "moonshot-v1-128k"),
                    "fallback": "local_dashboard_rules",
                },
                "weekly_optimize": {
                    "provider": provider,
                    "model": old.get("model", "moonshot-v1-128k"),
                    "fallback": "local_weekly_report",
                },
                "title_rewrite": {
                    "provider": provider,
                    "model": old.get("model", "moonshot-v1-128k"),
                    "fallback": "local_title_rules",
                },
                "note_deep_analysis": {
                    "provider": provider,
                    "model": "moonshot-v1-32k-vision-preview",
                    "fallback": "local_note_diagnosis",
                },
                "image_understanding": {
                    "provider": provider,
                    "model": "moonshot-v1-32k-vision-preview",
                    "fallback": "local_ocr_or_empty",
                },
            },
        }

    def get_task(self, task_name):
        """获取某个 task 的完整配置 dict（含 provider/model/fallback）"""
        task = self.tasks.get(task_name, {})
        if not task:
            return None

        provider_name = task.get("provider", "")
        provider_cfg = self.providers.get(provider_name, {})

        # 从环境变量读取 API key（优先级最高）
        env_key_name = provider_cfg.get("api_key_env", "")
        api_key = os.environ.get(env_key_name, "") if env_key_name else ""

        # 如果环境变量没配，尝试 provider 里的 api_key 字段（兼容旧配置）
        if not api_key:
            api_key = provider_cfg.get("api_key", "")

        # 允许环境变量覆盖模型名
        model_env_map = {
            "dashboard_insight": "AI_FAST_MODEL",
            "weekly_optimize": "AI_FAST_MODEL",
            "title_rewrite": "AI_FAST_MODEL",
            "note_deep_analysis": "AI_DEEP_ANALYSIS_MODEL",
            "image_understanding": "AI_VISION_MODEL",
        }
        model = task.get("model", "")
        env_model = os.environ.get(model_env_map.get(task_name, ""), "")
        if env_model:
            model = env_model

        # 允许环境变量覆盖 provider
        if task_name in ("dashboard_insight", "weekly_optimize", "title_rewrite"):
            env_provider = os.environ.get("AI_DEFAULT_TEXT_PROVIDER", "")
            if env_provider:
                provider_name = env_provider
                # 重新取 provider 配置
                provider_cfg = self.providers.get(provider_name, {})
                env_key_name = provider_cfg.get("api_key_env", "")
                api_key = os.environ.get(env_key_name, "") if env_key_name else api_key
        elif task_name == "image_understanding":
            env_provider = os.environ.get("AI_VISION_PROVIDER", "")
            if env_provider:
                provider_name = env_provider
                provider_cfg = self.providers.get(provider_name, {})
                env_key_name = provider_cfg.get("api_key_env", "")
                api_key = os.environ.get(env_key_name, "") if env_key_name else api_key

        # 默认文本模型兜底
        default_model = os.environ.get("AI_DEFAULT_TEXT_MODEL", "")
        if not model and default_model:
            model = default_model

        base_url = provider_cfg.get("base_url", "")

        return {
            "provider": provider_name,
            "model": model,
            "base_url": base_url,
            "api_key": api_key,
            "api_key_env": env_key_name,
            "fallback": task.get("fallback", ""),
        }

    def has_api_key(self, task_name):
        """检查某个 task 的 API key 是否已配置"""
        cfg = self.get_task(task_name)
        if not cfg:
            return False
        key = cfg.get("api_key", "")
        return bool(key and not key.startswith("在这里"))


# 全局单例
_config_instance = None


def get_config():
    """获取全局 AIConfig 单例"""
    global _config_instance
    if _config_instance is None:
        _config_instance = AIConfig()
    return _config_instance


def reload_config():
    """强制重新加载配置（用于配置热更新）"""
    global _config_instance
    _config_instance = AIConfig()
    return _config_instance
