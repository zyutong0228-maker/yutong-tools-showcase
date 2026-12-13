#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ai_config
import ai_router
from ai_provider_diagnostics import classify_provider_exception
from ai_output_trust import classify_ai_error


class FakeConfig:
    def get_task(self, task_name):
        return {
            "provider": "test-provider",
            "model": "test-model",
            "base_url": "https://example.invalid/v1",
            "api_key": "test-api-key",
            "api_key_env": "TEST_API_KEY",
            "fallback": "",
        }


class FakeCompletions:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="ok"),
                )
            ],
            usage=SimpleNamespace(
                prompt_tokens=1,
                completion_tokens=1,
                total_tokens=2,
            ),
        )


class FakeClient:
    def __init__(self):
        self.completions = FakeCompletions()
        self.chat = SimpleNamespace(completions=self.completions)


class FakeProviderError(Exception):
    def __init__(self, *, status_code=None, body=None, request_id=None, response=None):
        super().__init__("Authorization Bearer sk-private prompt private-body")
        self.status_code = status_code
        self.body = body
        self.request_id = request_id
        self.response = response


class AiRouterTimeoutTest(unittest.TestCase):
    def test_truncation_and_unknown_usage_reach_generation_without_sdk_retry(self):
        client = FakeClient()
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='partial'), finish_reason='length')], usage=None)
        with patch.object(ai_router, 'get_config', return_value=FakeConfig()), patch.object(ai_router, '_get_openai_client', return_value=client) as factory, patch.object(ai_router, '_write_log'), patch.object(client.completions, 'create', return_value=response):
            result = ai_router.run_ai_task('note_deep_analysis', [{'role': 'user', 'content': 'fictional'}])
        self.assertEqual(result['finish_reason'], 'length')
        self.assertEqual(result['usage'], dict(prompt_tokens=None, completion_tokens=None, total_tokens=None))
        self.assertEqual(factory.call_args.kwargs['max_retries'], 0)


    def run_task(self, task_name):
        client = FakeClient()
        with patch.object(ai_router, "get_config", return_value=FakeConfig()), \
             patch.object(ai_router, "_get_openai_client", return_value=client), \
             patch.object(ai_router, "_write_log"):
            result = ai_router.run_ai_task(
                task_name,
                [{"role": "user", "content": "test"}],
            )
        self.assertTrue(result["ok"])
        return client.completions.calls

    def run_task_with_response_format(self, task_name, response_format):
        client = FakeClient()
        with patch.object(ai_router, "get_config", return_value=FakeConfig()), \
             patch.object(ai_router, "_get_openai_client", return_value=client), \
             patch.object(ai_router, "_write_log"):
            result = ai_router.run_ai_task(
                task_name,
                [{"role": "user", "content": "test"}],
                response_format=response_format,
            )
        self.assertTrue(result["ok"])
        return client.completions.calls

    def assert_single_call_with_timeout(self, task_name, expected_timeout):
        calls = self.run_task(task_name)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["timeout"], expected_timeout)
        self.assertNotIn("response_format", calls[0])

    def test_weekly_optimize_uses_120_second_timeout(self):
        self.assert_single_call_with_timeout("weekly_optimize", 120)

    def test_existing_long_timeout_tasks_stay_at_120_seconds(self):
        self.assert_single_call_with_timeout("note_deep_analysis", 120)
        self.assert_single_call_with_timeout("image_understanding", 120)

    def test_other_tasks_stay_at_60_seconds(self):
        self.assert_single_call_with_timeout("some_other_task", 60)

    def test_response_format_is_forwarded_when_explicitly_requested(self):
        calls = self.run_task_with_response_format(
            "weekly_optimize",
            {"type": "json_object"},
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["response_format"], {"type": "json_object"})

    def test_missing_key_keeps_stable_error_type_for_weekly_classification(self):
        config = FakeConfig()
        config.get_task = lambda _task_name: {
            **FakeConfig().get_task("weekly_optimize"),
            "api_key": "",
        }
        with patch.object(ai_router, "get_config", return_value=config), \
             patch.object(ai_router, "_write_log"):
            result = ai_router.run_ai_task(
                "weekly_optimize",
                [{"role": "user", "content": "test"}],
            )

        self.assertFalse(result["ok"])
        self.assertEqual(result["error_type"], "api_key_missing")

    def test_provider_timeout_uses_stable_redacted_type(self):
        client = FakeClient()
        client.completions.create = lambda **_kwargs: (_ for _ in ()).throw(
            TimeoutError("Authorization Bearer sk-private")
        )
        with patch.object(ai_router, "get_config", return_value=FakeConfig()), \
             patch.object(ai_router, "_get_openai_client", return_value=client), \
             patch.object(ai_router, "_write_log"):
            result = ai_router.run_ai_task(
                "weekly_optimize",
                [{"role": "user", "content": "test"}],
            )

        self.assertFalse(result["ok"])
        self.assertEqual(result["error_type"], "provider_timeout")
        self.assertNotIn("private", str(result))

    def test_weekly_client_disables_sdk_retries(self):
        client = FakeClient()
        with patch.object(ai_router, "get_config", return_value=FakeConfig()), \
             patch.object(ai_router, "_get_openai_client", return_value=client) as factory, \
             patch.object(ai_router, "_write_log"):
            result = ai_router.run_ai_task(
                "weekly_optimize",
                [{"role": "user", "content": "test"}],
            )

        self.assertTrue(result["ok"])
        factory.assert_called_once_with(
            "https://example.invalid/v1",
            "test-api-key",
            max_retries=0,
        )

    def test_provider_failure_categories_cover_call_layer_cases(self):
        cases = [
            (401, {"error": {"code": "invalid_api_key"}}, "authentication"),
            (403, {"error": {"code": "permission_denied"}}, "permission"),
            (402, {"error": {"code": "insufficient_balance"}}, "quota"),
            (429, {"error": {"type": "rate_limit_error"}}, "rate_limit"),
            (400, {"error": {"code": "invalid_request_error"}}, "invalid_request"),
            (400, {"error": {"code": "model_not_found"}}, "model_unavailable"),
            (408, {"error": {"code": "request_timeout"}}, "timeout"),
            (500, {"error": {"code": "server_error"}}, "provider_server"),
            (503, None, "provider_server"),
            (418, None, "unknown_call"),
        ]
        for status, body, category in cases:
            with self.subTest(status=status, category=category):
                response = SimpleNamespace(
                    status_code=status,
                    headers={"x-request-id": "request-safe-1"},
                    content=b"present",
                )
                result = classify_provider_exception(FakeProviderError(
                    status_code=status,
                    body=body,
                    response=response,
                ))
                self.assertEqual(result["error_category"], category)
                self.assertTrue(result["response_received"])
                self.assertTrue(result["request_reached_provider"])
                self.assertEqual(result["request_id"], "request-safe-1")
                self.assertNotIn("private", str(result))

    def test_connection_failure_has_no_provider_response(self):
        ApiConnectionError = type("APIConnectionError", (FakeProviderError,), {})
        result = classify_provider_exception(ApiConnectionError())

        self.assertEqual(result["error_category"], "network")
        self.assertTrue(result["connection_failed"])
        self.assertFalse(result["response_received"])
        self.assertFalse(result["request_reached_provider"])

    def test_provider_diagnostic_is_default_off_and_allowlisted(self):
        client = FakeClient()
        response = SimpleNamespace(
            status_code=402,
            headers={"x-request-id": "request-safe-2"},
            content=b"private response body",
        )
        client.completions.create = lambda **_kwargs: (_ for _ in ()).throw(
            FakeProviderError(
                status_code=402,
                body={
                    "error": {
                        "code": "insufficient_balance",
                        "type": "billing_error",
                        "message": "private prompt and sk-secret",
                    }
                },
                response=response,
            )
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "provider.jsonl"
            with patch.object(ai_router, "get_config", return_value=FakeConfig()), \
                 patch.object(ai_router, "_get_openai_client", return_value=client), \
                 patch.object(ai_router, "_write_log"), \
                 patch.dict(os.environ, {}, clear=True):
                result = ai_router.run_ai_task(
                    "weekly_optimize",
                    [{"role": "user", "content": "private prompt"}],
                )
                self.assertFalse(path.exists())

            with patch.object(ai_router, "get_config", return_value=FakeConfig()), \
                 patch.object(ai_router, "_get_openai_client", return_value=client), \
                 patch.object(ai_router, "_write_log"), \
                 patch.dict(os.environ, {
                     ai_router.PROVIDER_DIAGNOSTIC_PATH_ENV: str(path),
                 }, clear=True):
                result = ai_router.run_ai_task(
                    "weekly_optimize",
                    [{"role": "user", "content": "private prompt"}],
                )

            self.assertEqual(result["error_type"], "provider_quota")
            records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["httpStatus"], 402)
            self.assertEqual(records[0]["providerErrorCode"], "insufficient_balance")
            self.assertEqual(records[0]["errorCategory"], "quota")
            self.assertTrue(records[0]["responseBodyPresent"])
            forbidden = ("sk-secret", "private prompt", "private response body")
            serialized = json.dumps(records, ensure_ascii=False)
            self.assertTrue(all(marker not in serialized for marker in forbidden))


class LocalAiEnvironmentTest(unittest.TestCase):
    def test_ai_config_construction_does_not_read_local_credentials(self):
        with patch.object(ai_config, "load_local_ai_env") as loader:
            ai_config.AIConfig()

        loader.assert_not_called()

    def test_missing_local_ai_env_is_non_fatal(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.env"
            self.assertEqual(ai_config.load_local_ai_env(missing), set())

    def test_local_ai_env_loads_only_allowed_keys_without_overriding_process_env(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".fupan_env"
            env_file.write_text(
                "export DEEPSEEK_API_KEY=local-key\n"
                "export KIMI_API_KEY='kimi-key'\n"
                "export MOONSHOT_API_KEY=moonshot-key\n"
                "export UNKNOWN_SECRET=ignored\n"
                "export OPENAI_API_KEY=$(unsafe-command)\n",
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {"DEEPSEEK_API_KEY": "process-key", "KIMI_API_KEY": ""},
                clear=True,
            ):
                loaded = ai_config.load_local_ai_env(env_file)

                self.assertEqual(os.environ["DEEPSEEK_API_KEY"], "process-key")
                self.assertEqual(os.environ["KIMI_API_KEY"], "")
                self.assertEqual(os.environ["MOONSHOT_API_KEY"], "moonshot-key")
                self.assertEqual(loaded, {"MOONSHOT_API_KEY"})
                self.assertNotIn("UNKNOWN_SECRET", loaded)
                self.assertNotIn("OPENAI_API_KEY", loaded)

    def test_ai_error_categories_are_distinct_and_redacted(self):
        cases = {
            "api_key_missing": "AI_CONFIG_ERROR",
            "AuthenticationError 401": "AI_AUTH_ERROR",
            "PermissionDeniedError 403": "AI_PERMISSION_ERROR",
            "insufficient_quota": "AI_PERMISSION_ERROR",
            "RateLimitError 429": "AI_BUSY",
            "InternalServerError 503": "AI_BUSY",
            "NotFoundError 404": "AI_MODEL_UNAVAILABLE",
        }

        for raw, expected_code in cases.items():
            with self.subTest(raw=raw):
                result = classify_ai_error(raw)
                self.assertEqual(result["code"], expected_code)
                self.assertNotIn(raw, result["message"])

    def test_provider_error_types_keep_distinct_user_categories(self):
        cases = {
            "provider_auth": "AI_AUTH_ERROR",
            "provider_permission": "AI_PERMISSION_ERROR",
            "provider_quota": "AI_QUOTA_ERROR",
            "provider_rate_limit": "AI_RATE_LIMIT",
            "provider_model_unavailable": "AI_MODEL_UNAVAILABLE",
            "provider_invalid_request": "AI_REQUEST_ERROR",
            "provider_timeout": "AI_TIMEOUT",
            "provider_connection": "AI_UNAVAILABLE",
            "provider_server_error": "AI_SERVICE_ERROR",
            "provider_api_error": "AI_INTERNAL_ERROR",
        }
        for raw, expected_code in cases.items():
            with self.subTest(raw=raw):
                result = classify_ai_error(raw)
                self.assertEqual(result["code"], expected_code)
                self.assertIn("已保留本地周报", result["message"])


if __name__ == "__main__":
    unittest.main()
