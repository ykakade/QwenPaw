# -*- coding: utf-8 -*-
"""Decision model checks agree with what the decision slot accepts."""

import json

import httpx2
import pytest
from fastapi import HTTPException

import qwenpaw.providers.provider_manager as provider_manager_module
from qwenpaw.app.routers.model_validation import validate_model_slot
from qwenpaw.providers.openai_provider import OpenAIProvider
from qwenpaw.providers.provider import (
    ModelConnectionResult,
    ModelInfo,
    ProviderInfo,
)
from qwenpaw.providers.provider_manager import ProviderManager

MODEL = "sensenova-decision"
ALIYUN = "aliyun-tokenplan"


@pytest.fixture(name="manager")
def isolated_manager(monkeypatch, tmp_path):
    monkeypatch.setattr(
        provider_manager_module,
        "SECRET_DIR",
        tmp_path / ".qwenpaw.secret",
    )
    return ProviderManager()


@pytest.fixture(name="reachable_models_api")
def reachable_models_api_fixture(monkeypatch):
    """Let every OpenAI-compatible ``/v1/models`` request succeed."""

    async def check_connection(_self, timeout=5):
        del timeout
        return True, ""

    monkeypatch.setattr(OpenAIProvider, "check_connection", check_connection)


async def _add_custom_provider(manager, **overrides):
    return await manager.add_custom_provider(
        ProviderInfo(
            **{
                "id": "relay",
                "name": "Relay",
                "base_url": "https://relay.example/v1",
                "api_key": "relay-key",
                "extra_models": [
                    ModelInfo(id=MODEL, name=MODEL, model_type="decision"),
                    ModelInfo(id="chat", name="chat"),
                ],
                **overrides,
            },
        ),
    )


def _error(status):
    return httpx2.Response(status, json={"error": {"message": "nope"}})


def _answer(request):
    questions = json.loads(request.content)["questions"]
    return httpx2.Response(
        200,
        json={
            "model": MODEL,
            "answers": {
                key: {"type": "noul", "noul": 0.8} for key in questions
            },
            "usage": {"input_tokens": 20, "output_tokens": 1},
        },
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("reachable_models_api")
@pytest.mark.parametrize(
    "chat_model",
    [
        "OpenAIChatModel",
        "OpenAIResponseModel",
        "AnthropicChatModel",
        "GeminiChatModel",
    ],
)
async def test_unsupported_provider_never_reports_available(
    manager,
    chat_model,
):
    info = await _add_custom_provider(manager, chat_model=chat_model)
    result = await manager.check_provider_model("relay", MODEL)

    assert (result.success, result.status) == (False, "incompatible_api")
    assert "does not support decision models" in result.message
    with pytest.raises(HTTPException) as exc_info:
        validate_model_slot(manager, "relay", MODEL, "decision")
    assert exc_info.value.status_code == 400
    assert info.supports_decision_models is False


@pytest.mark.asyncio
async def test_chat_models_keep_the_chat_check(manager, monkeypatch):
    await _add_custom_provider(manager)
    checked = []

    async def check(_self, model_id, timeout=5):
        del timeout
        checked.append(model_id)
        return ModelConnectionResult(success=True)

    monkeypatch.setattr(OpenAIProvider, "check_model_connection", check)

    assert (await manager.check_provider_model("relay", "chat")).success
    assert checked == ["chat"]


@pytest.mark.asyncio
async def test_changing_model_type_discards_the_old_check(manager):
    await _add_custom_provider(manager)
    await manager.check_provider_model("relay", MODEL)

    await manager.update_model_config("relay", MODEL, {"model_type": "chat"})

    model = manager.get_provider("relay").get_model_info(MODEL)
    assert model.availability_status == "unverified"
    validate_model_slot(manager, "relay", MODEL, "chat")


@pytest.mark.asyncio
@pytest.mark.usefixtures("reachable_models_api")
@pytest.mark.parametrize(
    ("status", "expected"),
    [(200, "available"), (404, "model_not_found")],
)
async def test_mixed_provider_checks_the_decision_endpoint(
    manager,
    mock_typesafe,
    status,
    expected,
):
    await manager.update_provider_async(ALIYUN, {"api_key": "key"})
    await manager.add_model_to_provider(
        ALIYUN,
        ModelInfo(id=MODEL, name=MODEL, model_type="decision"),
    )
    paths = []

    def handler(request):
        paths.append(request.url.path)
        return _answer(request) if status == 200 else _error(status)

    mock_typesafe(handler)
    result = await manager.check_provider_model(ALIYUN, MODEL)

    assert paths == ["/compatible-mode/v1/systemone"]
    assert (result.status, result.verification) == (expected, "live")
    info = await manager.get_provider_info(ALIYUN)
    assert info.supports_decision_models is True


async def _self_hosted_typesafe(manager):
    await manager.update_provider_async(
        "typesafe",
        {"api_key": "key", "base_url": "https://decision.example"},
    )
    await manager.add_model_to_provider(
        "typesafe",
        ModelInfo(id=MODEL, name=MODEL, model_type="decision"),
    )
    return manager.get_provider("typesafe")


@pytest.mark.asyncio
async def test_connection_check_accepts_systemone_only_endpoint(
    manager,
    mock_typesafe,
):
    provider = await _self_hosted_typesafe(manager)
    models = []

    def handler(request):
        if request.url.path == "/v1/models":
            return _error(404)
        models.append(json.loads(request.content)["model"])
        return _answer(request)

    mock_typesafe(handler)

    assert await provider.check_connection() == (True, "")
    assert models == [MODEL]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("listing", "decision", "expected_paths"),
    [
        (404, 401, ["/v1/models", "/v1/systemone"]),
        (401, 200, ["/v1/models"]),
    ],
)
async def test_connection_check_still_reports_real_failures(
    manager,
    mock_typesafe,
    listing,
    decision,
    expected_paths,
):
    provider = await _self_hosted_typesafe(manager)
    paths = []

    def handler(request):
        paths.append(request.url.path)
        listed = request.url.path == "/v1/models"
        return _error(listing if listed else decision)

    mock_typesafe(handler)
    success, message = await provider.check_connection()

    assert success is False
    assert "401" in message
    assert paths == expected_paths
