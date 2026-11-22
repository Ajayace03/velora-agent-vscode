"""Tests for the Gemini provider and velora.llm, using a fake google-genai client."""
import unittest
from types import SimpleNamespace

from helpers import FakeProvider

from google.genai import errors, types
from pydantic import BaseModel

from velora import llm
from velora.providers.base import ProviderError
from velora.providers.gemini import DEFAULT_MODEL, GeminiProvider


class Answer(BaseModel):
    value: int


def api_error(code: int, message: str = "error") -> errors.APIError:
    return errors.APIError(code, {"error": {"code": code, "message": message, "status": "X"}})


def response(text: str, parsed=None, prompt_tokens=100, output_tokens=20, thinking_tokens=5):
    return SimpleNamespace(text=text, parsed=parsed, usage_metadata=SimpleNamespace(
        prompt_token_count=prompt_tokens, candidates_token_count=output_tokens,
        thoughts_token_count=thinking_tokens))


class FakeClient:
    """Returns (or raises) the queued outcomes in order and records each request."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.requests = []
        self.models = self

    def generate_content(self, model, contents, config):
        self.requests.append({"model": model, "contents": contents, "config": config})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def provider(*outcomes, **kwargs):
    client = FakeClient(*outcomes)
    return GeminiProvider(client=client, sleep=lambda s: None, **kwargs), client


class GeminiProviderTests(unittest.TestCase):
    def test_default_model_and_request_settings(self):
        p, client = provider(response("hello"))
        result = p.complete("hi", thinking="medium")
        self.assertEqual(result.text, "hello")
        request = client.requests[0]
        self.assertEqual(request["model"], DEFAULT_MODEL)
        config: types.GenerateContentConfig = request["config"]
        self.assertIsNone(config.temperature)  # newer models reject temperature
        self.assertEqual(config.thinking_config.thinking_level, types.ThinkingLevel.MEDIUM)
        self.assertIsNone(config.response_schema)

    def test_schema_request_and_parsed_result(self):
        p, client = provider(response('{"value": 7}', parsed=Answer(value=7)))
        result = p.complete("x", schema=Answer)
        self.assertEqual(result.parsed, Answer(value=7))
        config = client.requests[0]["config"]
        self.assertIs(config.response_schema, Answer)
        self.assertEqual(config.response_mime_type, "application/json")

    def test_parses_text_when_sdk_left_parsed_empty(self):
        p, _ = provider(response('{"value": 3}', parsed=None))
        self.assertEqual(p.complete("x", schema=Answer).parsed, Answer(value=3))

    def test_retries_once_on_schema_mismatch_then_fails(self):
        p, client = provider(response("not json"), response('{"value": 1}'))
        self.assertEqual(p.complete("x", schema=Answer).parsed.value, 1)
        self.assertEqual(len(client.requests), 2)

        p, _ = provider(response("bad"), response("still bad"))
        with self.assertRaises(ProviderError):
            p.complete("x", schema=Answer)

    def test_retries_rate_limits_and_server_errors(self):
        p, client = provider(api_error(429), api_error(503), response("ok"))
        result = p.complete("x")
        self.assertEqual(result.text, "ok")
        self.assertEqual(len(client.requests), 3)

    def test_gives_up_after_max_retries(self):
        p, _ = provider(*[api_error(429)] * 3, max_retries=2)
        with self.assertRaisesRegex(ProviderError, "rate limit"):
            p.complete("x")

    def test_friendly_errors(self):
        p, _ = provider(api_error(401))
        with self.assertRaisesRegex(ProviderError, "API key"):
            p.complete("x")
        p, _ = provider(api_error(404), model="gemini-unknown")
        with self.assertRaisesRegex(ProviderError, "gemini-unknown"):
            p.complete("x")

    def test_drops_thinking_for_models_without_it(self):
        p, client = provider(api_error(400, "Thinking level is not supported for this model"), response("ok"))
        self.assertEqual(p.complete("x").text, "ok")
        self.assertIsNone(client.requests[1]["config"].thinking_config)

    def test_usage_adds_up_across_retries(self):
        p, _ = provider(response("bad"), response('{"value": 2}'))
        usage = p.complete("x", schema=Answer).usage
        self.assertEqual((usage.input_tokens, usage.output_tokens, usage.thinking_tokens, usage.calls), (200, 40, 10, 2))


class LlmModuleTests(unittest.TestCase):
    def tearDown(self):
        llm.configure(None)

    def test_records_usage_and_describes_provider(self):
        fake = FakeProvider()
        llm.configure(fake)
        llm.reset_usage()
        llm.complete("a" * 400)
        llm.complete("b" * 40)
        self.assertEqual(llm.usage.calls, 2)
        self.assertEqual(llm.usage.input_tokens, 110)
        self.assertEqual(llm.describe(), "fake (fake-model)")

    def test_not_configured_without_key(self):
        import os
        from unittest import mock
        llm.configure(None)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(llm.is_configured())
            with self.assertRaises(ProviderError):
                llm.complete("x")


if __name__ == "__main__":
    unittest.main()
