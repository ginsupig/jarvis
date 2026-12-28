import httpx
import pytest
import local_llm


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{"data": None}, {"data": {}}, [], {"unexpected": True}])
async def test_health_handles_malformed_model_lists(payload):
    llm = local_llm.LocalLLM(model="fake",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)))
    result = await llm.health()
    assert result["ok"] is False
    assert result["reason"] == "invalid model-list response"


@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "0", "-5", "bad"])
def test_nonfinite_or_nonpositive_timeouts_use_default(monkeypatch, value):
    monkeypatch.setenv("JARVIS_LOCAL_LLM_TIMEOUT", value)
    assert local_llm.LocalLLM.from_env().timeout == local_llm.DEFAULT_TIMEOUT_SEC


@pytest.mark.asyncio
async def test_health_ignores_nonstring_model_ids():
    llm = local_llm.LocalLLM(model="fake", transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={"data": [{"id": []}, {"id": "fake"}]})))
    result = await llm.health()
    assert result["models"] == ["fake"]
    assert result["model_present"] is True
