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
