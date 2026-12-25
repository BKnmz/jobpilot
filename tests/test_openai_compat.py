"""OpenAI-compatible provider: against a fake HTTP server, no network."""
import pytest

from fake_openai_server import FakeOpenAIServer
from jobpilot import db, llm


@pytest.fixture
def server():
    with FakeOpenAIServer() as srv:
        yield srv


@pytest.fixture
def provider(server, monkeypatch):
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", server.url + "/")      # trailing slash is tolerated
    monkeypatch.setenv("OPENAI_COMPAT_API_KEY", server.key)
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "custom")
    monkeypatch.setattr(llm, "RETRY_DELAY", 0)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    prov = llm.OpenAICompatibleProvider()
    monkeypatch.setitem(llm._providers, prov.name, prov)
    db.set_setting("llm_provider", prov.name)
    return prov


def _post_bodies(server):
    return [r["body"] for r in server.requests if r["method"] == "POST"]


# --- registration and availability -------------------------------------------------

def test_registered_next_to_gemini():
    assert {"gemini", "openai_compat"} <= set(llm.providers())


def test_availability_needs_url_and_key_only_for_hosted_presets(monkeypatch):
    prov = llm.OpenAICompatibleProvider()
    for var in ("OPENAI_COMPAT_BASE_URL", "OPENAI_COMPAT_API_KEY", "OPENAI_COMPAT_PRESET"):
        monkeypatch.setenv(var, "")
    assert not prov.available()
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "openai")
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", llm.PRESETS["openai"]["base_url"])
    assert not prov.available() and prov.key_url.startswith("https://platform.openai.com")
    monkeypatch.setenv("OPENAI_COMPAT_API_KEY", "sk-x")
    assert prov.available() and prov.min_interval > 0
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "ollama")
    monkeypatch.setenv("OPENAI_COMPAT_API_KEY", "")
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", llm.PRESETS["ollama"]["base_url"])
    assert prov.available() and prov.min_interval == 0


def test_presets_are_complete():
    assert set(llm.PRESETS) == {"openai", "mistral", "groq", "deepseek", "openrouter", "ollama",
                                "lmstudio", "custom"}
    for key, preset in llm.PRESETS.items():
        assert {"label", "base_url", "key_url", "needs_key", "score_hints", "write_hints"} <= set(preset), key
    assert not llm.PRESETS["ollama"]["needs_key"] and not llm.PRESETS["lmstudio"]["needs_key"]
    assert llm.PRESETS["groq"]["base_url"] == "https://api.groq.com/openai/v1"


# --- list_models, generate ---------------------------------------------------------

def test_list_models_uses_models_endpoint_with_bearer_key(provider, server):
    assert provider.list_models() == ["gpt-9", "gpt-9-mini", "text-embedding-9"]
    assert server.requests[0] == {"method": "GET", "path": "/v1/models"}


def test_local_server_without_key_sends_no_auth_header(monkeypatch):
    with FakeOpenAIServer(key="") as srv:
        monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", srv.url)
        monkeypatch.setenv("OPENAI_COMPAT_API_KEY", "")
        monkeypatch.setenv("OPENAI_COMPAT_PRESET", "lmstudio")
        prov = llm.OpenAICompatibleProvider()
        assert prov.generate("hi", model="gpt-9") .startswith("Here you go")


def test_generate_plain_and_json_mode(provider, server):
    assert "ok" in provider.generate("hi", model="gpt-9", system="be brief", max_tokens=50)
    body = _post_bodies(server)[0]
    assert body["messages"] == [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]
    assert body["max_tokens"] == 50 and "response_format" not in body
    assert provider.generate("hi", model="gpt-9", want_json=True) == '{"ok": true}'
    assert _post_bodies(server)[1]["response_format"] == {"type": "json_object"}


def test_json_mode_rejected_retries_once_without_and_remembers(provider, server):
    text = provider.generate("hi", model="no-json", want_json=True)
    assert llm.parse_json(text) == {"ok": True}                          # fenced answer parses tolerantly
    bodies = _post_bodies(server)
    assert ["response_format" in b for b in bodies] == [True, False]
    provider.generate("again", model="no-json", want_json=True)
    assert ["response_format" in b for b in _post_bodies(server)] == [True, False, False]


# --- error mapping -----------------------------------------------------------------

def test_http_errors_map_to_existing_retry_logic(provider):
    with pytest.raises(Exception) as err:
        provider.generate("hi", model="limited")
    assert llm.is_rate_limit(err.value) and llm.is_retryable(err.value)
    with pytest.raises(Exception) as err:
        provider.generate("hi", model="busy")
    assert llm.is_retryable(err.value) and not llm.is_rate_limit(err.value)
    for model in ("missing", "missing-400"):
        with pytest.raises(Exception) as err:
            provider.generate("hi", model=model)
        assert llm._is_model_unavailable(err.value), model


def test_rejected_key_gives_clear_message_and_hides_the_key(provider, server, monkeypatch):
    monkeypatch.setenv("OPENAI_COMPAT_API_KEY", "sk-wrong-key-123")
    with pytest.raises(llm.LLMError) as err:
        provider.generate("hi", model="gpt-9")
    text = str(err.value)
    assert "rejected the key" in text and "401" in text
    assert "sk-wrong-key-123" not in text and not llm.is_retryable(err.value)
    assert all("sk-wrong-key-123" not in e for _, _, e in llm.check_models(provider))


def test_unreachable_server_is_a_plain_message(monkeypatch):
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "custom")
    with pytest.raises(llm.LLMError, match="Could not reach"):
        llm.OpenAICompatibleProvider().list_models()


def test_llm_generate_retries_and_falls_back_to_recommended_model(provider, server):
    db.set_setting("model_write_openai_compat", "missing")
    assert "ok" in llm.generate("hi")                                    # 404 -> recommended model
    assert [b["model"] for b in _post_bodies(server)] == ["missing", "gpt-9"]
    server.requests.clear()
    db.set_setting("model_write_openai_compat", "limited")
    assert "ok" in llm.generate("hi")                                    # 3 tries on 429, then fallback
    assert [b["model"] for b in _post_bodies(server)] == ["limited"] * 3 + ["gpt-9"]


def test_llm_generate_json_end_to_end(provider):
    db.set_setting("model_write_openai_compat", "no-json")
    assert llm.generate_json("hi") == {"ok": True}


def test_check_models_works_for_this_provider(provider):
    db.set_setting("model_score_openai_compat", "missing")
    results = {t: (m, e) for t, m, e in llm.check_models(provider)}
    assert results["write"] == ("gpt-9", "") and results["score"][0] == "missing" and "404" in results["score"][1]


def test_check_models_survives_a_server_without_model_list(monkeypatch):
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "custom")
    results = llm.check_models(llm.OpenAICompatibleProvider())
    assert all(err for _, _, err in results)


def test_redact_covers_the_key(provider):
    assert llm.redact("bad key sk-fake-secret", provider) == "bad key ***"


# --- default model per preset ------------------------------------------------------

@pytest.mark.parametrize("preset, models, score, write", [
    ("openai", ["gpt-5", "gpt-5-mini", "gpt-5-nano", "gpt-5-mini-2025-08-07", "gpt-4o", "text-embedding-3-small",
                "gpt-5-search-preview"], "gpt-5-nano", "gpt-5"),
    ("openai", ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini", "whisper-1"], "gpt-4.1-mini", "gpt-4.1"),
    ("mistral", ["mistral-large-latest", "mistral-small-latest", "mistral-small-2503", "mistral-medium-latest",
                 "mistral-embed"], "mistral-small-latest", "mistral-medium-latest"),
    ("groq", ["llama-3.1-8b-instant", "llama-3.3-70b-versatile", "whisper-large-v3"],
     "llama-3.1-8b-instant", "llama-3.3-70b-versatile"),
    ("deepseek", ["deepseek-chat", "deepseek-reasoner"], "deepseek-chat", "deepseek-chat"),
    ("openrouter", ["openai/gpt-5-mini", "openai/gpt-5", "google/gemini-2.5-flash-lite", "google/gemini-2.5-flash"],
     "google/gemini-2.5-flash-lite", "openai/gpt-5"),
    ("ollama", ["llama3.2:3b", "qwen2.5:7b", "qwen2.5:32b", "qwen2.5-coder:32b", "nomic-embed-text:latest"],
     "qwen2.5:7b", "qwen2.5:32b"),
    ("lmstudio", ["qwen2.5-7b-instruct", "llama-3.3-70b-instruct"], "qwen2.5-7b-instruct", "llama-3.3-70b-instruct"),
    ("custom", ["acme-large", "acme-mini"], "acme-mini", "acme-large"),
])
def test_pick_default_per_preset(preset, models, score, write):
    assert llm.pick_default(preset, models, "score") == score
    assert llm.pick_default(preset, models, "write") == write
    assert llm.pick_default(preset, models) == write


def test_pick_default_fallbacks():
    assert llm.pick_default("ollama", ["llama3.2:latest"], "score") == "llama3.2:latest"   # only one model
    assert llm.pick_default("ollama", ["llama3.2:3b", "qwen2.5:14b"], "score") == "qwen2.5:14b"   # 7B+ preferred
    assert llm.pick_default("ollama", ["qwen2.5-coder:7b", "qwen2.5:7b"], "write") == "qwen2.5:7b"
    assert llm.pick_default("openai", ["tts-1"], "write") == "tts-1"                         # nothing usable
    assert llm.pick_default("groq", []) == ""
    assert llm.pick_default("some-addon", ["x-mini", "x-big"], "score") == "x-mini"          # unknown provider


def test_pick_default_keeps_gemini_behaviour():
    models = ["gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash"]
    assert llm.pick_default("gemini", models, "score") == llm.pick_gemini_default(models, "score")
    assert llm.pick_default("gemini", models) == "gemini-3.8-flash"


def test_default_model_comes_from_the_live_list(provider):
    assert provider.default_model("score") == "gpt-9-mini"  # custom hints: "mini" is small and cheap
    assert provider.default_model("write") == "gpt-9"
    assert llm.model_for("write", provider) == "gpt-9"
    assert db.get_setting("model_write_openai_compat") == "gpt-9"


# --- JSON mode, token budget, empty answers ------------------------------------------

def test_unrelated_400_does_not_drop_json_mode(provider, server):
    with pytest.raises(Exception, match="temperature"):
        provider.generate("hi", model="bad-400", want_json=True)
    assert len(_post_bodies(server)) == 1 and "bad-400" not in provider._no_json_mode


def test_json_mode_is_remembered_only_after_the_plain_retry_works(provider, monkeypatch):
    calls = []

    def fake_request(method, path, payload=None):
        calls.append(dict(payload))
        if "response_format" in payload:
            raise llm.ProviderHTTPError(400, "HTTP 400: response_format is not supported")
        raise llm.ProviderHTTPError(429, "429 rate limit: slow down")

    monkeypatch.setattr(provider, "_request", fake_request)
    with pytest.raises(llm.ProviderHTTPError):
        provider.generate("hi", model="m", want_json=True)
    assert not provider._no_json_mode and len(calls) == 2


def test_max_tokens_is_swapped_for_max_completion_tokens(provider, server):
    assert "ok" in provider.generate("hi", model="new-openai", max_tokens=300)
    bodies = _post_bodies(server)
    assert "max_tokens" in bodies[0] and bodies[1]["max_completion_tokens"] == 300 and "max_tokens" not in bodies[1]


def test_empty_answer_is_retried_once_with_a_bigger_budget(provider, server):
    assert "ok" in provider.generate("hi", model="reasoner", max_tokens=1000)
    assert [b.get("max_tokens") for b in _post_bodies(server)] == [1000, 4096]
    server.requests.clear()
    assert "ok" in provider.generate("hi", model="reasoner")                      # no budget given
    assert [b.get("max_tokens") for b in _post_bodies(server)] == [None, 4096]


def test_empty_answer_twice_is_an_error(provider, monkeypatch):
    monkeypatch.setattr(provider, "_request", lambda *a, **k: {"choices": [{"message": {"content": ""}}]})
    with pytest.raises(llm.LLMError, match="empty answer"):
        provider.generate("hi", model="m")


# --- timeouts, pace ----------------------------------------------------------------

def test_timeouts_and_pace_by_service(monkeypatch):
    prov = llm.OpenAICompatibleProvider()
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "ollama")
    assert prov.timeout == (10, 300) and prov.min_interval == 0
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "openai")
    assert prov.timeout == (10, 120)
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "custom")
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", "http://localhost:8000/v1")
    assert prov.min_interval == 0
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", "https://llm.example.com/v1")
    assert prov.min_interval == 1.0


def test_timeout_retries_for_hosted_but_not_for_local(provider, monkeypatch):
    import requests

    def slow(*a, **k):
        raise requests.Timeout("slow")

    monkeypatch.setattr(requests, "request", slow)
    with pytest.raises(Exception) as err:
        provider.generate("hi", model="m")
    assert llm.is_retryable(err.value)                                  # custom, hosted behaviour
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "ollama")
    with pytest.raises(llm.LLMError) as err:
        provider.generate("hi", model="m")
    assert not llm.is_retryable(err.value) and "local model" in str(err.value)


# --- 404 means wrong address, unless the model is named ---------------------------------

def test_404_from_wrong_address_names_the_address_and_v1(server, monkeypatch):
    wrong = server.url.replace("/v1", "/wrong")
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", wrong)
    monkeypatch.setenv("OPENAI_COMPAT_API_KEY", server.key)
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "custom")
    prov = llm.OpenAICompatibleProvider()
    for call in (prov.list_models, lambda: prov.generate("hi", model="gpt-9")):
        with pytest.raises(llm.LLMError) as err:
            call()
        assert wrong in str(err.value) and "/v1" in str(err.value)
        assert not llm._is_model_unavailable(err.value)


# --- address hygiene ---------------------------------------------------------------

@pytest.mark.parametrize("url, ok", [
    ("https://api.openai.com/v1", True), ("http://localhost:11434/v1", True),
    ("ftp://example.com/v1", False), ("example.com/v1", False), ("", False),
    ("https://user:secret@example.com/v1", False), ("https://sk-abc@example.com/v1", False),
])
def test_check_base_url(url, ok):
    assert (llm.check_base_url(url) == "") is ok


def test_base_url_ignores_unusable_addresses(monkeypatch):
    prov = llm.OpenAICompatibleProvider()
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "custom")
    for bad in ("ftp://example.com/v1", "https://u:p@example.com/v1"):
        monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", bad)
        assert prov.base_url() == "" and not prov.available()
    monkeypatch.setenv("OPENAI_COMPAT_BASE_URL", "https://example.com/v1/")
    assert prov.base_url() == "https://example.com/v1"


def test_is_local_url():
    assert llm.is_local_url("http://localhost:1/v1") and llm.is_local_url("http://127.0.0.1/v1")
    assert not llm.is_local_url("http://192.168.0.5:1/v1") and not llm.is_local_url("https://localhost.evil.com/v1")


# --- Ollama's own API ---------------------------------------------------------------

@pytest.fixture
def ollama(provider, monkeypatch):
    """The provider set to Ollama, with its HTTP calls recorded and answered from a list."""
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "ollama")
    calls, answers = [], []

    def request(method, path, payload=None, native=False):
        calls.append((path, native, dict(payload)))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(provider, "_request", request)
    return provider, calls, answers


def test_ollama_gets_room_for_the_whole_prompt_and_does_not_think(ollama):
    provider, calls, answers = ollama
    answers.append({"message": {"content": '{"score": 7}'}, "done_reason": "stop"})
    assert provider.generate("hello", model="m:8b", want_json=True) == '{"score": 7}'
    path, native, payload = calls[0]
    assert path == "/api/chat" and native
    assert payload["options"]["num_ctx"] == llm.OLLAMA_CONTEXT and payload["think"] is False
    assert payload["format"] == "json" and payload["stream"] is False


def test_ollama_model_without_a_thinking_switch_is_asked_again(ollama):
    provider, calls, answers = ollama
    answers += [llm.ProviderHTTPError(400, 'HTTP 400: "m" does not support thinking'),
                {"message": {"content": "ok"}, "done_reason": "stop"}]
    assert provider.generate("hello", model="m") == "ok"
    assert "think" not in calls[1][2]


def test_ollama_answer_that_was_cut_is_an_error(ollama):
    provider, _, answers = ollama
    answers.append({"message": {"content": "half a CV"}, "done_reason": "length"})
    with pytest.raises(llm.LLMError, match="before its answer was complete"):
        provider.generate("hello", model="m")


def test_ollama_native_address_is_next_to_v1(server, monkeypatch, provider):
    monkeypatch.setenv("OPENAI_COMPAT_PRESET", "ollama")
    with pytest.raises(llm.LLMError):
        provider.generate("hello", model="m")            # the fake server has no /api/chat
    assert server.requests[-1]["path"] == "/api/chat"
