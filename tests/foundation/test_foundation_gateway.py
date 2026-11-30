import json
import math

import pytest

from foundation import config, gateway
from foundation.gateway import Gateway, GatewayError, SpendCapReached

AI_KEY = "AIza" + "k" * 35
VX_KEY = "AQ." + "v" * 30
USER = [{"role": "user", "text": "hello"}]


class FakeHTTP:
    """Stands in for requests.post; `reply(url, body) -> (status, json)`."""

    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def __call__(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": dict(headers or {}), "json": json, "timeout": timeout})
        status, body = self.reply(url, json)
        return _Resp(status, body)


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


def _no_key():
    raise AssertionError("the key must not be read in fake mode")


@pytest.fixture
def use_key(monkeypatch):
    # Endpoint tests assume the default auto style; a repo .env may pin GEMINI_API_STYLE (e.g. ai_studio).
    monkeypatch.setattr(config, "GEMINI_API_STYLE", "auto")

    def set_key(key):
        monkeypatch.setattr(gateway, "_api_key", lambda: key)
    return set_key


def test_fake_function_mode(monkeypatch, log_lines):
    monkeypatch.setattr(gateway, "_api_key", _no_key)
    seen = {}

    def fn(step, messages, system, schema, tools):
        seen.update(step=step, messages=messages, system=system, schema=schema, tools=tools)
        return {"text": "hi there", "function_calls": [{"name": "lookup", "args": {"q": "B34b"}}]}

    gateway.set_fake(fn)
    tools = [{"name": "lookup", "description": "find", "parameters": {"type": "object", "properties": {}}}]
    res = Gateway("run-f").generate(step="interview", messages=USER, system="be brief", tools=tools)
    assert res.text == "hi there" and res.function_calls == [{"name": "lookup", "args": {"q": "B34b"}}]
    assert res.model_content == {"role": "model", "parts": [{"text": "hi there"},
                                                            {"functionCall": {"name": "lookup",
                                                                              "args": {"q": "B34b"}}}]}
    assert res.cost_usd == 0 and res.tokens_in == res.tokens_out == 0
    assert seen == {"step": "interview", "messages": USER, "system": "be brief", "schema": None, "tools": tools}
    row = log_lines("llm_calls")[-1]
    assert row["fake"] is True and row["cost_usd"] == 0.0 and row["ok"] is True and row["run_id"] == "run-f"
    assert row["function_calls"] == ["lookup"]


def test_fake_schema_data_and_text(monkeypatch):
    monkeypatch.setattr(gateway, "_api_key", _no_key)
    schema = {"type": "object", "properties": {"a": {"type": "integer"}}}
    gateway.set_fake(lambda *a: {"data": {"a": 1}})
    res = Gateway("r").generate(step="s", messages=USER, schema=schema)
    assert res.data == {"a": 1} and json.loads(res.text) == {"a": 1}
    gateway.set_fake(lambda *a: {"text": '{"a": 2}'})
    assert Gateway("r").generate(step="s", messages=USER, schema=schema).data == {"a": 2}


def test_fake_json_retry_mirrors_the_real_gateway(monkeypatch):
    monkeypatch.setattr(gateway, "_api_key", _no_key)
    steps, last_msgs = [], []

    def fn(step, messages, system, schema, tools):
        steps.append(step)
        last_msgs.append(messages[-1])
        return {} if len(steps) == 1 else {"data": {"ok": True}}

    gateway.set_fake(fn)
    res = Gateway("r").generate(step="extract", messages=USER, schema={"type": "object"})
    assert steps == ["extract", "extract:json_retry"] and res.data == {"ok": True}
    assert last_msgs[1] == {"role": "user", "text": "Reply again with valid JSON only."}


def test_env_placeholder(monkeypatch):
    monkeypatch.setattr(gateway, "_api_key", _no_key)
    monkeypatch.setenv("NM_FAKE_MODEL", "1")
    assert gateway.fake_active()
    assert Gateway("r").generate(step="s", messages=USER).text == gateway.FAKE_TEXT
    schema = {"type": "object", "properties": {"name": {"type": "string"}, "n": {"type": "integer"},
                                               "tags": {"type": "array", "items": {"type": "string"}},
                                               "kind": {"type": "string", "enum": ["x", "y"]},
                                               "flag": {"type": "boolean"}}}
    assert Gateway("r").generate(step="s", messages=USER, schema=schema).data == \
        {"name": "", "n": 0, "tags": [], "kind": "x", "flag": False}


def test_set_fake_none_turns_fake_mode_off():
    gateway.set_fake(lambda *a: {"text": "x"})
    gateway.set_fake(None)
    assert not gateway.fake_active()
    with pytest.raises(GatewayError):  # real path: the (missing) key file is the first thing it needs
        Gateway("r").generate(step="s", messages=USER)


def test_spend_cap(monkeypatch):
    monkeypatch.setenv("NM_FAKE_MODEL", "1")
    gateway._spend["capped"] = config.RUN_SPEND_CAP_USD
    with pytest.raises(SpendCapReached):
        Gateway("capped").generate(step="s", messages=USER)
    with pytest.raises(SpendCapReached):
        Gateway("capped").embed(["text"])
    assert Gateway("other-run").generate(step="s", messages=USER).text


def _gen_reply(text, usage=(1000, 200, 300)):
    return lambda url, body: (200, {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]},
                                                    "finishReason": "STOP"}],
                                    "usageMetadata": {"promptTokenCount": usage[0],
                                                      "candidatesTokenCount": usage[1],
                                                      "thoughtsTokenCount": usage[2]}})


def test_generate_request_building_ai_studio(monkeypatch, use_key, log_lines):
    use_key(AI_KEY)
    http = FakeHTTP(_gen_reply('{"ok": true}'))
    monkeypatch.setattr(gateway.requests, "post", http)
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    tools = [{"name": "lookup", "description": "find", "parameters": {"type": "object",
                                                                      "properties": {"q": {"type": "string"}}}}]
    msgs = [{"role": "user", "text": "hi"}, {"role": "model_raw", "content": {"role": "model", "parts": [
        {"functionCall": {"name": "lookup", "args": {}}, "thoughtSignature": "sig"}]}},
            {"role": "function_response", "name": "lookup", "response": {"rows": 1}}]
    res = Gateway("rb").generate(step="build", messages=msgs, system="be brief", schema=schema, tools=tools,
                                 max_output_tokens=512, temperature=0.2)
    call = http.calls[0]
    assert call["url"] == config.GEMINI_ENDPOINTS["ai_studio"].format(model=config.GEMINI_MODEL)
    assert call["headers"]["x-goog-api-key"] == AI_KEY
    body = call["json"]
    assert body["contents"] == [{"role": "user", "parts": [{"text": "hi"}]}, msgs[1]["content"],
                                {"role": "user", "parts": [{"functionResponse": {"name": "lookup",
                                                                                 "response": {"rows": 1}}}]}]
    gen = body["generationConfig"]
    assert gen["maxOutputTokens"] == 512 and gen["temperature"] == 0.2
    assert gen["thinkingConfig"] == {"thinkingLevel": config.GEMINI_THINKING_LEVEL}
    assert gen["responseMimeType"] == "application/json"
    assert gen["responseSchema"] == {"type": "OBJECT", "properties": {"ok": {"type": "BOOLEAN"}}, "required": ["ok"]}
    assert body["systemInstruction"] == {"parts": [{"text": "be brief"}]}
    assert body["tools"] == [{"functionDeclarations": [
        {"name": "lookup", "description": "find",
         "parameters": {"type": "OBJECT", "properties": {"q": {"type": "STRING"}}}}]}]
    assert res.data == {"ok": True} and res.tokens_in == 1000 and res.tokens_thinking == 300
    p_in, p_out = gateway.price_per_m(config.GEMINI_MODEL)
    assert res.cost_usd == round(1000 / 1e6 * p_in + 500 / 1e6 * p_out, 6)
    assert gateway._spend["rb"] == res.cost_usd
    row = log_lines("llm_calls")[-1]
    assert row["ok"] and "fake" not in row and row["cost_usd"] == res.cost_usd


def test_vertex_express_endpoint_for_aq_keys(monkeypatch, use_key):
    use_key(VX_KEY)
    http = FakeHTTP(_gen_reply("ready"))
    monkeypatch.setattr(gateway.requests, "post", http)
    assert Gateway("r").generate(step="ping", messages=USER).text == "ready"
    assert http.calls[0]["url"] == config.GEMINI_ENDPOINTS["vertex_express"].format(model=config.GEMINI_MODEL)


def test_http_error_never_shows_the_key(monkeypatch, use_key):
    use_key(AI_KEY)
    monkeypatch.setattr(gateway.requests, "post",
                        FakeHTTP(lambda u, b: (401, {"error": {"message": f"API key {AI_KEY} not valid"}})))
    with pytest.raises(GatewayError) as e:
        Gateway("r").generate(step="s", messages=USER)
    assert AI_KEY not in str(e.value) and "***" in str(e.value)
    assert AI_KEY not in (config.LOG_DIR / "llm_calls.jsonl").read_text(encoding="utf-8")


def test_embed_ai_studio_batches(monkeypatch, use_key, log_lines):
    use_key(AI_KEY)

    def reply(url, body):
        return 200, {"embeddings": [{"values": [float(len(r["content"]["parts"][0]["text"])), 1.0]}
                                    for r in body["requests"]]}

    http = FakeHTTP(reply)
    monkeypatch.setattr(gateway.requests, "post", http)
    texts = [f"text-{i}" for i in range(150)]
    vecs = Gateway("emb").embed(texts, step="index")
    assert len(http.calls) == 2
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:batchEmbedContents"
    assert http.calls[0]["url"] == url and http.calls[0]["headers"]["x-goog-api-key"] == AI_KEY
    first = http.calls[0]["json"]["requests"]
    assert len(first) == 100 and len(http.calls[1]["json"]["requests"]) == 50
    assert first[0] == {"model": "models/gemini-embedding-001", "content": {"parts": [{"text": "text-0"}]}}
    assert [v[0] for v in vecs] == [float(len(t)) for t in texts]
    row = log_lines("llm_calls")[-1]
    assert row["step"] == "index" and row["n_texts"] == 150 and row["model"] == "gemini-embedding-001"


def test_embed_vertex_express(monkeypatch, use_key, log_lines):
    use_key(VX_KEY)

    def reply(url, body):
        text = body["instances"][0]["content"]
        return 200, {"predictions": [{"embeddings": {"values": [float(len(text)), 0.5],
                                                     "statistics": {"token_count": 3}}}]}

    http = FakeHTTP(reply)
    monkeypatch.setattr(gateway.requests, "post", http)
    vecs = Gateway("emb-v").embed(["a", "bb", "ccc"])
    url = "https://aiplatform.googleapis.com/v1/publishers/google/models/gemini-embedding-001:predict"
    assert [c["url"] for c in http.calls] == [url] * 3
    assert [c["json"] for c in http.calls] == [{"instances": [{"content": t}]} for t in ("a", "bb", "ccc")]
    assert vecs == [[1.0, 0.5], [2.0, 0.5], [3.0, 0.5]]
    row = log_lines("llm_calls")[-1]
    assert row["tokens_in"] == 9 and row["cost_usd"] == round(9 / 1e6 * 0.15, 6) and not row["tokens_estimated"]


def test_build_embed_request_is_pure():
    [(url, body)] = gateway.build_embed_request("ai_studio", ["x", "y"])
    assert url.endswith("/models/gemini-embedding-001:batchEmbedContents")
    assert body == {"requests": [{"model": "models/gemini-embedding-001", "content": {"parts": [{"text": "x"}]}},
                                 {"model": "models/gemini-embedding-001", "content": {"parts": [{"text": "y"}]}}]}
    assert gateway.build_embed_request("vertex_express", ["x"])[0][1] == {"instances": [{"content": "x"}]}


def test_embed_fake_is_deterministic(monkeypatch, log_lines):
    monkeypatch.setattr(gateway, "_api_key", _no_key)
    monkeypatch.setenv("NM_FAKE_MODEL", "1")
    monkeypatch.setattr(config, "GEMINI_EMBED_DIM", 16)
    a = Gateway("e").embed(["hello", "world"])
    assert len(a) == 2 and all(len(v) == 16 for v in a)
    assert all(math.isclose(sum(x * x for x in v), 1.0, rel_tol=1e-9) for v in a)
    assert Gateway("e2").embed(["hello"])[0] == a[0] and a[0] != a[1]
    row = log_lines("llm_calls")[-1]
    assert row["fake"] is True and row["cost_usd"] == 0.0


def test_embed_input_checks(monkeypatch):
    monkeypatch.setenv("NM_FAKE_MODEL", "1")
    with pytest.raises(TypeError):
        Gateway("e").embed("not a list")
    assert Gateway("e").embed([]) == []


def test_parallel_function_responses_merge_into_one_user_turn():
    """Gemini needs all results of one model turn's parallel function calls in a single user content."""
    from foundation import gateway
    model_turn = {"role": "model", "parts": [
        {"functionCall": {"name": "get_form", "args": {"id": 1}}},
        {"functionCall": {"name": "get_award_details", "args": {"code": "M59"}}}]}
    msgs = [
        {"role": "user", "text": "hi"},
        {"role": "model_raw", "content": model_turn},
        {"role": "function_response", "name": "get_form", "response": {"ok": True}},
        {"role": "function_response", "name": "get_award_details", "response": {"ok": True}, "id": "c2"},
        {"role": "user", "text": "next"},
        {"role": "function_response", "name": "save_draft", "response": {"ok": True}},
    ]
    out = gateway._contents(msgs)
    assert [c["role"] for c in out] == ["user", "model", "user", "user", "user"]
    merged = out[2]["parts"]
    assert [p["functionResponse"]["name"] for p in merged] == ["get_form", "get_award_details"]
    assert "id" not in merged[0]["functionResponse"] and merged[1]["functionResponse"]["id"] == "c2"
    # a plain user text is never merged with function responses
    assert out[3]["parts"] == [{"text": "next"}]
    assert out[4]["parts"][0]["functionResponse"]["name"] == "save_draft"


def test_cached_tokens_bill_at_the_cache_rate(monkeypatch, use_key, log_lines):
    use_key(AI_KEY)
    monkeypatch.setattr(config, "GEMINI_MODEL", "gemini-3.8-flash")
    reply = {"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}, "finishReason": "STOP"}],
             "usageMetadata": {"promptTokenCount": 10000, "cachedContentTokenCount": 8000,
                               "candidatesTokenCount": 100, "thoughtsTokenCount": 50}}
    monkeypatch.setattr(gateway.requests, "post", FakeHTTP(lambda u, b: (200, reply)))
    res = Gateway("cache").generate(step="s", messages=USER)
    p_in, p_out = gateway.price_per_m("gemini-3.8-flash")
    p_cache = gateway.cache_price_per_m("gemini-3.8-flash")
    assert p_cache is not None and p_cache < p_in
    assert res.tokens_cached == 8000
    assert res.cost_usd == round(2000 / 1e6 * p_in + 8000 / 1e6 * p_cache + 150 / 1e6 * p_out, 6)
    assert log_lines("llm_calls")[-1]["tokens_cached"] == 8000


def test_unknown_cache_price_bills_cached_tokens_as_input():
    assert gateway.cache_price_per_m("no-such-model") is None
