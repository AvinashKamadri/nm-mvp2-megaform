"""Model gateway: the only door to Gemini for both MVPs. Shared, identical in both repos.

- One model and one configuration for the experiment (config.GEMINI_MODEL, GEMINI_THINKING_LEVEL).
- Plain text, JSON (schema) and function-calling replies; embeddings (config.GEMINI_EMBED_MODEL).
- Every call is logged: mvp, run, step, tokens in/out/thinking, latency, cost, errors.
- A spend cap per run stops runaway loops.
- The API key is read from GEMINI_API_KEY_FILE at call time; it is never printed or logged.
- Fake mode for tests: set_fake(fn) or env NM_FAKE_MODEL=1. Fake calls never touch the network or the key,
  are logged with fake=True and cost zero.

Message format (provider-neutral):
  {"role": "user", "text": "..."}
  {"role": "model", "text": "..."}
  {"role": "model_raw", "content": <Result.model_content from an earlier call>}   # keeps thought signatures
  {"role": "function_response", "name": "tool_name", "response": {...}}
"""
import hashlib
import json
import math
import os
import re
import time
from dataclasses import dataclass, field
from datetime import date

import requests

from . import config, logs

_KEY_RE = re.compile(r"(AIza[0-9A-Za-z_\-]{30,}|AQ\.[0-9A-Za-z_\-.]{20,})")
_spend = {}  # run_id -> usd
_fake_fn = None
FAKE_TEXT = "[fake model reply]"
AI_STUDIO_EMBED_BATCH = 100


class GatewayError(RuntimeError):
    pass


class SpendCapReached(GatewayError):
    pass


def set_fake(fn):
    """Test mode: fn(step, messages, system, schema, tools) -> {"text", "data", "function_calls"} (any may be
    omitted). set_fake(None) turns it off. With env NM_FAKE_MODEL=1 and no fn, a fixed placeholder is returned."""
    global _fake_fn
    _fake_fn = fn


def fake_active():
    return _fake_fn is not None or os.environ.get("NM_FAKE_MODEL", "0") == "1"


def _api_key():
    path = config.GEMINI_API_KEY_FILE
    if not path:
        raise GatewayError("GEMINI_API_KEY_FILE is not set (put the path in .env; never the key itself)")
    try:
        raw = open(path, encoding="utf-8").read()
    except OSError as e:
        raise GatewayError(f"cannot read the key file named in GEMINI_API_KEY_FILE ({e.__class__.__name__})") from None
    m = _KEY_RE.search(raw)
    key = m.group(0) if m else raw.strip().split()[-1] if raw.strip() else ""
    if not key:
        raise GatewayError("the key file is empty")
    return key


def _style(key):
    style = config.GEMINI_API_STYLE
    if style == "auto":
        style = "vertex_express" if key.startswith("AQ.") else "ai_studio"
    return style


def _redact(text, key):
    return _KEY_RE.sub("***", (text or "").replace(key, "***") if key else (text or ""))


def price_per_m(model, on=None):
    on = (on or date.today()).isoformat()
    rows = config.GEMINI_PRICES.get(model)
    if not rows:
        return None
    cur = rows[0]
    for r in rows:
        if r[0] <= on:
            cur = r
    return cur[1], cur[2]


def cache_price_per_m(model, on=None):
    """Price per 1M cached input tokens on a date, or None when unknown (then cached tokens bill as normal input)."""
    on = (on or date.today()).isoformat()
    rows = getattr(config, "GEMINI_CACHE_PRICES", {}).get(model)
    if not rows:
        return None
    cur = rows[0]
    for r in rows:
        if r[0] <= on:
            cur = r
    return cur[1]


def _upper_types(schema):
    """Gemini's responseSchema wants upper-case type names (OBJECT, STRING, ...)."""
    if isinstance(schema, dict):
        out = {}
        for k, v in schema.items():
            if k == "type" and isinstance(v, str):
                out[k] = v.upper()
            else:
                out[k] = _upper_types(v)
        return out
    if isinstance(schema, list):
        return [_upper_types(x) for x in schema]
    return schema


def _contents(messages):
    out = []
    for m in messages:
        r = m["role"]
        if r == "user":
            out.append({"role": "user", "parts": [{"text": m["text"]}]})
        elif r == "model":
            out.append({"role": "model", "parts": [{"text": m["text"]}]})
        elif r == "model_raw":
            out.append(m["content"])
        elif r == "function_response":
            # Gemini wants every result for one model turn's (parallel) function calls in ONE user turn,
            # in call order. Consecutive function_response messages are therefore merged into one content.
            fr = {"name": m["name"], "response": m["response"]}
            if m.get("id"):
                fr["id"] = m["id"]
            part = {"functionResponse": fr}
            prev = out[-1] if out else None
            if prev is not None and prev.get("role") == "user" and prev.get("parts") and all(
                    "functionResponse" in p for p in prev["parts"]):
                prev["parts"].append(part)
            else:
                out.append({"role": "user", "parts": [part]})
        else:
            raise GatewayError(f"unknown message role {r!r}")
    return out


def _placeholder(schema):
    """A minimal value that fits a JSON-schema-like dict (fake mode without a function)."""
    if not isinstance(schema, dict):
        return None
    if schema.get("enum"):
        return schema["enum"][0]
    t = str(schema.get("type") or "").lower()
    if t == "object":
        return {k: _placeholder(v) for k, v in (schema.get("properties") or {}).items()}
    return {"array": [], "string": "", "integer": 0, "number": 0, "boolean": False}.get(t)


def fake_vector(text, dim=None):
    """Deterministic unit vector for a text (fake-mode embeddings)."""
    dim = int(dim or config.GEMINI_EMBED_DIM)
    seed = hashlib.sha256(str(text).encode("utf-8")).digest()
    vals, counter = [], 0
    while len(vals) < dim:
        block = hashlib.sha256(seed + counter.to_bytes(4, "big")).digest()
        counter += 1
        vals += [int.from_bytes(block[i:i + 4], "big") / 2 ** 31 - 1.0 for i in range(0, 32, 4)]
    vals = vals[:dim]
    norm = math.sqrt(sum(v * v for v in vals)) or 1.0
    return [v / norm for v in vals]


def build_embed_request(style, texts, model=None):
    """[(url, body)] for one embedding call: AI Studio batches up to 100 texts; Vertex express sends one each."""
    model = model or config.GEMINI_EMBED_MODEL
    url = config.GEMINI_EMBED_ENDPOINTS[style].format(model=model)
    if style == "ai_studio":
        return [(url, {"requests": [{"model": f"models/{model}", "content": {"parts": [{"text": t}]}}
                                    for t in texts[i:i + AI_STUDIO_EMBED_BATCH]]})
                for i in range(0, len(texts), AI_STUDIO_EMBED_BATCH)]
    return [(url, {"instances": [{"content": t}]}) for t in texts]


@dataclass
class Result:
    text: str = ""
    data: object = None                      # parsed JSON when a schema was given
    function_calls: list = field(default_factory=list)  # [{"name":..., "args": {...}}]
    model_content: dict = None               # pass back as {"role": "model_raw", "content": ...}
    finish_reason: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_thinking: int = 0
    tokens_cached: int = 0                   # part of tokens_in, billed at the cache rate
    cost_usd: float = 0.0
    latency_ms: int = 0


class Gateway:
    def __init__(self, run_id, model=None):
        self.run_id = run_id
        self.model = model or config.GEMINI_MODEL

    def _check_cap(self):
        spent = _spend.get(self.run_id, 0.0)
        if spent >= config.RUN_SPEND_CAP_USD:
            raise SpendCapReached(f"run {self.run_id} reached the ${config.RUN_SPEND_CAP_USD} cap")

    def generate(self, *, step, messages, system=None, schema=None, tools=None,
                 max_output_tokens=None, temperature=None):
        self._check_cap()
        if fake_active():
            res = self._fake(step, messages, system, schema, tools)
            if schema is not None and res.data is None and not res.function_calls:
                retry = list(messages) + [{"role": "user", "text": "Reply again with valid JSON only."}]
                res = self._fake(step + ":json_retry", retry, system, schema, tools)
            return res

        gen = {"maxOutputTokens": int(max_output_tokens or config.GEMINI_MAX_OUTPUT_TOKENS)}
        if config.GEMINI_THINKING_LEVEL:
            gen["thinkingConfig"] = {"thinkingLevel": config.GEMINI_THINKING_LEVEL}
        if temperature is not None:
            gen["temperature"] = temperature
        if schema is not None:
            gen["responseMimeType"] = "application/json"
            gen["responseSchema"] = _upper_types(schema)
        body = {"contents": _contents(messages), "generationConfig": gen}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if tools:
            body["tools"] = [{"functionDeclarations": [
                {"name": t["name"], "description": t.get("description", ""),
                 **({"parameters": _upper_types(t["parameters"])} if t.get("parameters") else {})}
                for t in tools]}]

        res = self._post(step, body)
        if schema is not None and res.data is None and not res.function_calls:
            # one retry with a reminder, as both designs specify
            body["contents"].append({"role": "user", "parts": [{"text": "Reply again with valid JSON only."}]})
            res = self._post(step + ":json_retry", body)
        return res

    def _fake(self, step, messages, system, schema, tools):
        t0 = time.time()
        _contents(messages)  # same message validation as a real call
        if _fake_fn is not None:
            out = _fake_fn(step, messages, system, schema, tools) or {}
        else:
            out = {"text": FAKE_TEXT} if schema is None else {"data": _placeholder(schema)}
        calls = [{"name": c.get("name"), "args": c.get("args") or {}} for c in out.get("function_calls") or []]
        data, text = out.get("data"), out.get("text")
        if schema is not None:
            if data is None and text:
                try:
                    data = json.loads(text)
                except ValueError:
                    data = None
            if text is None and data is not None:
                text = json.dumps(data, ensure_ascii=False)
        res = Result(text=(text or "").strip(), data=data, function_calls=calls, finish_reason="STOP")
        parts = ([{"text": res.text}] if res.text else []) + \
                [{"functionCall": {"name": c["name"], "args": c["args"]}} for c in calls]
        res.model_content = {"role": "model", "parts": parts}
        res.latency_ms = int((time.time() - t0) * 1000)
        extra = {"output_text": res.text[:20000]} if logs.log_text_enabled() else {}
        logs.log("llm_calls", self.run_id, step, model=self.model, ok=True, fake=True, tokens_in=0, tokens_out=0,
                 tokens_thinking=0, cost_usd=0.0, latency_ms=res.latency_ms, finish_reason=res.finish_reason,
                 function_calls=[c["name"] for c in calls], thinking_level=config.GEMINI_THINKING_LEVEL, **extra)
        return res

    def _http_json(self, step, url, key, body, model):
        """POST with retries on 429/5xx; returns (json, t0). Errors are logged with the key redacted."""
        headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
        t0 = time.time()
        err = None
        for attempt in range(4):
            try:
                r = requests.post(url, headers=headers, json=body, timeout=config.GEMINI_TIMEOUT_S)
            except requests.RequestException as e:
                err = f"{e.__class__.__name__}"
                time.sleep(2 ** attempt)
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                err = f"HTTP {r.status_code}"
                time.sleep(2 ** attempt * 2)
                continue
            if r.status_code != 200:
                msg = _redact(r.text[:400], key)
                logs.log("llm_calls", self.run_id, step, model=model, ok=False, http=r.status_code,
                         error=msg, latency_ms=int((time.time() - t0) * 1000))
                raise GatewayError(f"Gemini HTTP {r.status_code}: {msg}")
            return r.json(), t0
        logs.log("llm_calls", self.run_id, step, model=model, ok=False, error=err,
                 latency_ms=int((time.time() - t0) * 1000))
        raise GatewayError(f"Gemini call failed after retries: {err}")

    def _post(self, step, body):
        key = _api_key()
        url = config.GEMINI_ENDPOINTS[_style(key)].format(model=self.model)
        j, t0 = self._http_json(step, url, key, body, self.model)
        return self._parse(step, body, j, t0)

    def _parse(self, step, body, j, t0):
        res = Result(latency_ms=int((time.time() - t0) * 1000))
        cand = (j.get("candidates") or [{}])[0]
        content = cand.get("content") or {"role": "model", "parts": []}
        content.setdefault("role", "model")
        res.model_content = content
        res.finish_reason = cand.get("finishReason", "")
        texts = []
        for p in content.get("parts", []):
            if p.get("thought"):
                continue
            if "text" in p:
                texts.append(p["text"])
            if "functionCall" in p:
                fc = p["functionCall"]
                res.function_calls.append({"name": fc.get("name"), "args": fc.get("args") or {}})
        res.text = "".join(texts).strip()
        if body["generationConfig"].get("responseMimeType") == "application/json" and res.text:
            try:
                res.data = json.loads(res.text)
            except ValueError:
                res.data = None
        u = j.get("usageMetadata") or {}
        res.tokens_in = u.get("promptTokenCount", 0)
        res.tokens_out = u.get("candidatesTokenCount", 0)
        res.tokens_thinking = u.get("thoughtsTokenCount", 0)
        # Cached input tokens (implicit caching is automatic on current Gemini models) are included in
        # promptTokenCount but bill at the lower cache rate.
        res.tokens_cached = min(u.get("cachedContentTokenCount", 0) or 0, res.tokens_in)
        p = price_per_m(self.model)
        if p:
            pc = cache_price_per_m(self.model)
            pc = p[0] if pc is None else pc
            fresh = res.tokens_in - res.tokens_cached
            res.cost_usd = round(fresh / 1e6 * p[0] + res.tokens_cached / 1e6 * pc
                                 + (res.tokens_out + res.tokens_thinking) / 1e6 * p[1], 6)
        _spend[self.run_id] = _spend.get(self.run_id, 0.0) + res.cost_usd
        extra = {}
        if logs.log_text_enabled():
            extra = {"output_text": res.text[:20000]}
        logs.log("llm_calls", self.run_id, step, model=self.model, ok=True, tokens_in=res.tokens_in,
                 tokens_out=res.tokens_out, tokens_thinking=res.tokens_thinking, tokens_cached=res.tokens_cached,
                 cost_usd=res.cost_usd, latency_ms=res.latency_ms, finish_reason=res.finish_reason,
                 function_calls=[c["name"] for c in res.function_calls],
                 thinking_level=config.GEMINI_THINKING_LEVEL, **extra)
        return res

    def embed(self, texts, step="embed"):
        """Embedding vectors (config.GEMINI_EMBED_MODEL, gemini-embedding-001), one per text, in order."""
        if isinstance(texts, str):
            raise TypeError("embed() takes a list of texts")
        texts = [str(t) for t in texts]
        if not texts:
            return []
        self._check_cap()
        model = config.GEMINI_EMBED_MODEL
        t0 = time.time()
        if fake_active():
            vectors = [fake_vector(t) for t in texts]
            logs.log("llm_calls", self.run_id, step, model=model, ok=True, fake=True, kind_detail="embed",
                     n_texts=len(texts), tokens_in=0, tokens_out=0, tokens_thinking=0, cost_usd=0.0,
                     latency_ms=int((time.time() - t0) * 1000))
            return vectors
        key = _api_key()
        style = _style(key)
        vectors, tokens, estimated = [], 0, False
        for url, body in build_embed_request(style, texts, model):
            j, _ = self._http_json(step, url, key, body, model)
            if style == "ai_studio":
                got = [e.get("values") or [] for e in j.get("embeddings") or []]
                estimated = True
                tokens += sum(max(1, len(r["content"]["parts"][0]["text"]) // 4) for r in body["requests"])
            else:
                preds = j.get("predictions") or []
                got = [(p.get("embeddings") or {}).get("values") or [] for p in preds]
                for p in preds:
                    stat = ((p.get("embeddings") or {}).get("statistics") or {}).get("token_count")
                    if stat is None:
                        estimated = True
                        stat = max(1, len(body["instances"][0]["content"]) // 4)
                    tokens += int(stat)
            vectors += got
        if len(vectors) != len(texts) or any(not v for v in vectors):
            logs.log("llm_calls", self.run_id, step, model=model, ok=False, error="embedding count mismatch",
                     n_texts=len(texts), latency_ms=int((time.time() - t0) * 1000))
            raise GatewayError(f"expected {len(texts)} embeddings, got {len(vectors)}")
        p = price_per_m(model)
        cost = round(tokens / 1e6 * p[0], 6) if p else 0.0
        _spend[self.run_id] = _spend.get(self.run_id, 0.0) + cost
        logs.log("llm_calls", self.run_id, step, model=model, ok=True, kind_detail="embed", n_texts=len(texts),
                 tokens_in=tokens, tokens_estimated=estimated, tokens_out=0, tokens_thinking=0, cost_usd=cost,
                 latency_ms=int((time.time() - t0) * 1000), dims=len(vectors[0]))
        return vectors


def ping(run_id="ping"):
    """Tiny live check: returns (ok, model, tokens, cost). Never prints the key."""
    g = Gateway(run_id)
    r = g.generate(step="ping", messages=[{"role": "user", "text": "Reply with the single word: ready"}],
                   max_output_tokens=256)
    return {"ok": bool(r.text), "reply": r.text[:40], "model": g.model, "tokens_in": r.tokens_in,
            "tokens_out": r.tokens_out, "tokens_thinking": r.tokens_thinking, "cost_usd": r.cost_usd,
            "latency_ms": r.latency_ms}
