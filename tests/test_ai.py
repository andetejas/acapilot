import json
from types import SimpleNamespace

import pytest

from acapilot.ai import AIError, Diagnosis, GroqProvider, OllamaProvider, _parse_result, evidence_packet
from acapilot.config import AIConfig, load
from acapilot.models import AppInfo


def app_info():
    return AppInfo("/subscriptions/private/resourceGroups/private/providers/app", "payments-api", "dev",
                   "private-rg", "private-subscription", "westeurope", "Succeeded", "Running",
                   "payments--v2", "payments--v1", "private.example", "")


def test_ai_config_defaults_off_and_reads_nested_provider_options(tmp_path):
    defaults = load(str(tmp_path / "missing.toml"))
    assert defaults.ai == AIConfig()
    path = tmp_path / "ai.toml"
    path.write_text('[ai]\nenabled = true\nprovider = "groq"\n[ai.groq]\nmodel = "model-x"\n', encoding="utf-8")
    cfg = load(str(path))
    assert cfg.ai.enabled and cfg.ai.provider == "groq" and cfg.ai.groq_model == "model-x"
    assert not cfg.note


def test_evidence_packet_uses_allowlist_and_redacts_credentials():
    finding = SimpleNamespace(severity="warning", title="Auth token failed", detail="password=hunter2",
                              evidence=["Bearer abc.def.ghi", "login token=abc123"], confidence="low")
    packet = evidence_packet(app_info(), [finding], {"errors": ["client_secret:topsecret"],
                                                   "app_json": {"secret": "must-not-ship"}})
    serialized = json.dumps(packet)
    for private in ("/subscriptions/private", "private-rg", "private-subscription", "private.example",
                    "must-not-ship", "hunter2", "abc123", "topsecret"):
        assert private not in serialized
    assert "payments-api" in serialized and "payments--v2" in serialized


def test_ai_result_rejects_invalid_shape_and_unverified_evidence():
    packet = {"deterministic_findings": [{"evidence": ["Image pull failed with 401"]}]}
    raw = json.dumps({"problem": "Image pull failed", "failure_point": "startup", "probable_cause": "auth",
                      "confidence": "medium", "evidence": ["Image pull failed with 401", "invented evidence"],
                      "next_checks": ["Check registry identity"]})
    result = _parse_result(raw, packet)
    assert isinstance(result, Diagnosis)
    assert result.evidence == ["Image pull failed with 401"]
    with pytest.raises(AIError, match="confidence"):
        _parse_result(raw.replace('"medium"', '"certain"'), packet)


def test_ollama_rejects_url_with_embedded_credentials():
    with pytest.raises(AIError, match="without embedded credentials"):
        OllamaProvider("http://user:password@localhost:11434", "model")


def test_ollama_posts_json_mode_and_parses_response(monkeypatch):
    seen = {}

    def post(url, **kwargs):
        seen.update(url=url, **kwargs)
        return SimpleNamespace(status_code=200, json=lambda: {"message": {"content": '{"result":true}'}})

    monkeypatch.setattr("acapilot.ai.requests.post", post)
    assert OllamaProvider("http://localhost:11434", "local-model")._complete("{}") == '{"result":true}'
    assert seen["url"] == "http://localhost:11434/api/chat"
    assert seen["json"]["format"] == "json" and seen["json"]["stream"] is False


def test_groq_uses_env_key_and_structured_json(monkeypatch):
    from acapilot import ai

    monkeypatch.setenv("GROQ_API_KEY", "not-in-config")
    provider = ai.create_provider(AIConfig(enabled=True, provider="groq"))
    seen = {}

    def post(url, **kwargs):
        seen.update(url=url, **kwargs)
        return SimpleNamespace(status_code=200, json=lambda: {"choices": [{"message": {"content": "{}"}}]})

    monkeypatch.setattr("acapilot.ai.requests.post", post)
    assert isinstance(provider, GroqProvider)
    assert provider._complete("{}") == "{}"
    assert seen["headers"]["Authorization"] == "Bearer not-in-config"
    assert seen["json"]["response_format"] == {"type": "json_object"}


def test_groq_requires_environment_key(monkeypatch):
    from acapilot import ai

    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(AIError, match="GROQ_API_KEY"):
        ai.create_provider(AIConfig(enabled=True, provider="groq"))


def test_ai_provider_factory_is_disabled_by_default():
    from acapilot import ai

    with pytest.raises(AIError, match="disabled"):
        ai.create_provider(AIConfig())
