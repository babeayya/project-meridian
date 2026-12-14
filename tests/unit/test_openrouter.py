import json

import httpx
import pytest
from pydantic import BaseModel

from app.core.config import Settings
from app.providers.llm.openrouter import OpenRouterClient


class SampleOut(BaseModel):
    answer: str


def _make_client(handler, fallbacks=("fallback/a:free", "fallback/b:free")):
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenRouterClient(http, "sk-test", "primary/model:free",
                            fallback_models=fallbacks)


async def test_falls_back_on_402_to_working_model():
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_models.append(body["model"])
        if body["model"] == "primary/model:free":
            return httpx.Response(402, json={"error": "Payment Required"})
        return httpx.Response(200, json={
            "model": body["model"],
            "choices": [{"message": {"content": '{"answer": "ok"}'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        })

    client = _make_client(handler)
    res = await client.structured(SampleOut, "sys", "usr")
    assert res.output.answer == "ok"
    assert res.usage.model == "fallback/a:free"
    assert seen_models == ["primary/model:free", "fallback/a:free"]


async def test_falls_back_on_empty_content():
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_models.append(body["model"])
        if body["model"] == "primary/model:free":
            return httpx.Response(200, json={
                "model": body["model"],
                "choices": [{"message": {"content": ""}}],
            })
        return httpx.Response(200, json={
            "model": body["model"],
            "choices": [{"message": {"content": '{"answer": "recovered"}'}}],
            "usage": {"prompt_tokens": 8, "completion_tokens": 4},
        })

    client = _make_client(handler)
    res = await client.structured(SampleOut, "sys", "usr")
    assert res.output.answer == "recovered"
    assert seen_models == ["primary/model:free", "fallback/a:free"]


async def test_401_does_not_try_fallback_models():
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_models.append(body["model"])
        return httpx.Response(401, json={"error": "Unauthorized"})

    client = _make_client(handler)
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        await client.structured(SampleOut, "sys", "usr")
    assert exc_info.value.response.status_code == 401
    assert seen_models == ["primary/model:free"]


def test_settings_parses_fallback_model_list():
    s = Settings(
        _env_file=None,
        llm_fallback_models=" model-a:free , model-b:free , ",
    )
    assert s.llm_fallback_model_list == ["model-a:free", "model-b:free"]


def test_settings_has_default_free_fallbacks():
    s = Settings(_env_file=None)
    assert "nvidia/nemotron-3-ultra-550b-a55b:free" in s.llm_fallback_model_list
    assert "openrouter/free" in s.llm_fallback_model_list


def test_settings_auto_configures_gemini_when_gemini_key_present():
    s = Settings(
        _env_file=None,
        gemini_api_key="AQ.test_gemini",
        openrouter_api_key="sk-or-test",
        llm_model_analysis="nvidia/nemotron-3-ultra-550b-a55b:free",
        llm_model_classify="nvidia/nemotron-3.5-lightning:free",
    )
    assert s.resolved_llm_base_url == (
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    )
    assert s.resolved_llm_api_key == "AQ.test_gemini"
    assert s.resolved_llm_model_analysis == "gemini-3.1-flash-lite"
    assert s.resolved_llm_model_classify == "gemini-3.1-flash-lite"
    assert s.llm_fallback_model_list == [
        "gemini-3.1-flash-lite",
        "gemini-flash-lite-latest",
        "gemini-3-flash-preview",
    ]


def test_settings_auto_configures_groq_when_groq_key_present():
    s = Settings(
        _env_file=None,
        groq_api_key="gsk_test",
        openrouter_api_key="sk-or-test",
        llm_model_analysis="nvidia/nemotron-3-ultra-550b-a55b:free",
        llm_model_classify="nvidia/nemotron-3.5-lightning:free",
    )
    assert s.resolved_llm_base_url == "https://api.groq.com/openai/v1/chat/completions"
    assert s.resolved_llm_api_key == "gsk_test"
    assert s.resolved_llm_model_analysis == "llama-3.3-70b-versatile"
    assert s.resolved_llm_model_classify == "llama-3.1-8b-instant"
    assert s.llm_fallback_model_list == ["llama-3.1-8b-instant"]


async def test_client_uses_custom_base_url_without_openrouter_header():
    captured_urls: list[str] = []
    has_x_title: list[bool] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        has_x_title.append("x-title" in request.headers)
        return httpx.Response(200, json={
            "model": "llama-3.3-70b-versatile",
            "choices": [{"message": {"content": '{"answer": "fast"}'}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
        })

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = OpenRouterClient(
        http, "gsk_test", "llama-3.3-70b-versatile",
        base_url="https://api.groq.com/openai/v1/chat/completions",
    )
    res = await client.structured(SampleOut, "sys", "usr")
    assert res.output.answer == "fast"
    assert captured_urls == ["https://api.groq.com/openai/v1/chat/completions"]
    assert has_x_title == [False]
