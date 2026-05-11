import asyncio, json, os, secrets, yaml
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException, Header, Depends
from fastapi.responses import StreamingResponse
import httpx
import litellm

DIR = Path.home() / ".nemoclaw"
DIR.mkdir(mode=0o700, exist_ok=True)

TOKEN_FILE = DIR / "proxy-token"
if not TOKEN_FILE.exists():
    TOKEN_FILE.write_text(secrets.token_urlsafe(32))
    TOKEN_FILE.chmod(0o600)
INTERNAL_TOKEN = TOKEN_FILE.read_text().strip()

MODEL_FILE = DIR / "current-model"
MODELS_FILE = DIR / "models.json"
ROUTING_FILE = DIR / "routing"
KEY_FILE = DIR / "openrouter-key"
CONFIG_FILE = Path.home() / "proxy" / "litellm_config.yaml"

OLLAMA_BASE = "http://localhost:11434"
TIER_NAMES = ("SIMPLE", "MEDIUM", "COMPLEX", "REASONING")

litellm.drop_params = True
litellm.suppress_debug_info = True

tiers_map: dict[str, str] = {}
default_tier_model: str = ""
heartbeat_model: str = ""
_routellm_thresholds: dict = {}
_bert_router = None
_thread_pool = ThreadPoolExecutor(max_workers=2)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global tiers_map, default_tier_model, heartbeat_model, _routellm_thresholds, _bert_router
    if KEY_FILE.exists():
        os.environ["OPENROUTER_API_KEY"] = KEY_FILE.read_text().strip()
    cfg = yaml.safe_load(CONFIG_FILE.read_text())
    auto_entry = next(
        (m for m in cfg.get("model_list", []) if m.get("model_name") == "auto"), None
    )
    if auto_entry:
        rcfg = auto_entry["litellm_params"].get("complexity_router_config", {})
        tiers_map = dict(rcfg.get("tiers", {}))
        heartbeat_model = rcfg.get("heartbeat_model", tiers_map.get("SIMPLE", ""))
        _routellm_thresholds = rcfg.get("routellm_thresholds", {
            "simple_medium": 0.35, "medium_complex": 0.60, "complex_reasoning": 0.85
        })
        checkpoint = rcfg.get("routellm_checkpoint", "routellm/bert_gpt4_augmented")
        default_tier_model = (
            auto_entry["litellm_params"].get("complexity_router_default_model")
            or tiers_map.get("SIMPLE", "")
        )
    print(f"[proxy] tiers loaded: {tiers_map}", flush=True)
    print(f"[proxy] heartbeat_model: {heartbeat_model}", flush=True)

    # Load RouteLLM BERT router (runs in thread pool — torch is synchronous).
    # Set a dummy OPENAI_API_KEY to bypass routellm's import-time OpenAI client
    # init (used only by SWRankingRouter, not BERTRouter).
    try:
        os.environ.setdefault("OPENAI_API_KEY", "dummy-not-used")
        from routellm.routers.routers import BERTRouter
        _bert_router = BERTRouter(checkpoint_path=checkpoint, num_labels=3)
        print(f"[proxy] RouteLLM BERT router loaded: {checkpoint}", flush=True)
    except Exception as e:
        print(f"[proxy] RouteLLM load failed (non-fatal): {e!r}", flush=True)

    yield


def _score_to_tier(score: float) -> str:
    t = _routellm_thresholds
    if score >= t.get("complex_reasoning", 0.75):
        return "REASONING"
    if score >= t.get("medium_complex", 0.55):
        return "COMPLEX"
    if score >= t.get("simple_medium", 0.25):
        return "MEDIUM"
    return "SIMPLE"


async def classify_request(user_msg: str, tools_present: bool) -> str:
    if not user_msg.strip():
        return "SIMPLE"
    if _bert_router is None:
        return "COMPLEX" if tools_present else "SIMPLE"
    loop = asyncio.get_event_loop()
    try:
        score = await asyncio.wait_for(
            loop.run_in_executor(_thread_pool, _bert_router.calculate_strong_win_rate, user_msg[:2000]),
            timeout=5.0,
        )
        tier = _score_to_tier(score)
        print(f"[proxy] routellm score={score:.3f} -> {tier}", flush=True)
        return tier
    except Exception as e:
        print(f"[proxy] routellm failed: {e!r} -> defaulting {'COMPLEX' if tools_present else 'SIMPLE'}", flush=True)
        return "COMPLEX" if tools_present else "SIMPLE"


app = FastAPI(lifespan=lifespan)


def load_models() -> dict:
    if not MODELS_FILE.exists():
        return {}
    return json.loads(MODELS_FILE.read_text())


def get_routing_mode() -> str:
    return ROUTING_FILE.read_text().strip() if ROUTING_FILE.exists() else "manual"


def verify(authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Missing Authorization")
    if not secrets.compare_digest(authorization[7:], INTERNAL_TOKEN):
        raise HTTPException(403, "Invalid token")


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "routing": get_routing_mode(),
        "model": MODEL_FILE.read_text().strip() if MODEL_FILE.exists() else None,
    }


@app.get("/v1/models")
async def list_models(_=Depends(verify)):
    catalog = load_models()
    return {
        "object": "list",
        "data": [
            {"id": k, "object": "model", "owned_by": v.get("owned_by", "openrouter")}
            for k, v in catalog.items()
        ],
    }


@app.get("/routing")
async def get_routing(_=Depends(verify)):
    return {"auto": get_routing_mode() == "auto"}


@app.post("/routing")
async def set_routing(request: Request, _=Depends(verify)):
    body = await request.json()
    auto = body.get("auto")
    if not isinstance(auto, bool):
        raise HTTPException(400, 'Expected {"auto": true|false}')
    ROUTING_FILE.write_text("auto" if auto else "manual")
    return {"auto": auto}


@app.post("/switch")
async def switch_model(request: Request, _=Depends(verify)):
    body = await request.json()
    model = body.get("model", "").strip()
    catalog = load_models()
    if catalog and model not in catalog:
        raise HTTPException(400, f"Unknown model '{model}'. Available: {list(catalog)}")
    MODEL_FILE.write_text(model)
    return {"switched_to": model, "config": catalog.get(model, {})}


@app.post("/v1/chat/completions")
async def chat(request: Request, _=Depends(verify)):
    body = await request.json()
    body.pop("model", None)  # always strip baked model — workaround for NemoClaw #733
    body.pop("stream", None)  # always stream; avoid duplicate kwarg
    messages = body.pop("messages", [])

    def _to_text(c):
        if isinstance(c, str): return c
        if isinstance(c, list):
            return " ".join(p.get("text","") for p in c if isinstance(p, dict))
        return ""

    last_user = next((_to_text(m.get("content","")) for m in reversed(messages) if m.get("role")=="user"), "")
    tool_names = [t.get("function",{}).get("name") for t in body.get("tools",[]) if isinstance(t, dict)]
    print(f"[proxy] mode={get_routing_mode()} msgs={len(messages)} tools={tool_names or None} last_user={last_user[:120]!r}", flush=True)

    ALLOWED_KWARGS = {
        "frequency_penalty",
        "logit_bias",
        "logprobs",
        "top_logprobs",
        "max_tokens",
        "max_completion_tokens",
        "n",
        "presence_penalty",
        "response_format",
        "seed",
        "stop",
        "temperature",
        "top_p",
        "tools",
        "tool_choice",
        "parallel_tool_calls",
        "user",
        "thinking"
    }

    safe_kwargs = {k: v for k, v in body.items() if k in ALLOWED_KWARGS}

    if get_routing_mode() == "auto":
        if "HEARTBEAT.md" in last_user or "HEARTBEAT_OK" in last_user:
            import time as _time, json as _json
            _ts = int(_time.time())
            def _hb():
                yield f'data: {_json.dumps({"id":f"hb-{_ts}","object":"chat.completion.chunk","created":_ts,"model":"synthetic","choices":[{"index":0,"delta":{"role":"assistant","content":"HEARTBEAT_OK"},"finish_reason":None}]})}\n\n'
                yield f'data: {_json.dumps({"id":f"hb-{_ts}","object":"chat.completion.chunk","created":_ts,"model":"synthetic","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]})}\n\n'
                yield "data: [DONE]\n\n"
            print("[proxy] heartbeat -> synthetic", flush=True)
            return StreamingResponse(_hb(), media_type="text/event-stream")
        else:
            tier = await classify_request(
                last_user,
                tools_present=bool(body.get("tools")),
            )
            target_model = tiers_map.get(tier, default_tier_model)

        kwargs = dict(safe_kwargs)
        if target_model.startswith("ollama"):
            kwargs.setdefault("api_base", OLLAMA_BASE)

        stream_gen = await litellm.acompletion(
            model=target_model, messages=messages, stream=True, **kwargs
        )
    else:
        if not MODEL_FILE.exists():
            raise HTTPException(500, "No model set. Write one to ~/.nemoclaw/current-model")
        model = MODEL_FILE.read_text().strip()
        catalog = load_models()
        config = catalog.get(model, {})

        kwargs = dict(safe_kwargs)

        if "max_output_tokens" in config:
            kwargs["max_tokens"] = min(
                kwargs.get("max_tokens", float("inf")), config["max_output_tokens"]
            )
        if config.get("is_reasoning") and kwargs.get("max_tokens", 0) < 4096:
            kwargs["max_tokens"] = max(kwargs.get("max_tokens", 0), 8192)
        if not config.get("is_reasoning"):
            kwargs.pop("thinking", None)

        stream_gen = await litellm.acompletion(
            model=model, messages=messages, stream=True, **kwargs
        )

    async def sse():
        try:
            async for chunk in stream_gen:
                yield f"data: {chunk.model_dump_json()}\n\n"
        except Exception:
            pass
        yield "data: [DONE]\n\n"

    return StreamingResponse(sse(), media_type="text/event-stream")


GOOGLE_API_BASE = "https://www.googleapis.com"
GOOGLE_AUTH_BASE = "https://oauth2.googleapis.com"
_STRIP_HEADERS = {"host", "content-length", "transfer-encoding", "content-encoding"}


async def _google_proxy(upstream: str, path: str, request: Request) -> StreamingResponse:
    url = f"{upstream}/{path}"
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _STRIP_HEADERS}
    body = await request.body()
    async with httpx.AsyncClient(follow_redirects=True, timeout=30.0) as client:
        resp = await client.request(
            method=request.method,
            url=url,
            headers=headers,
            content=body or None,
            params=dict(request.query_params),
        )
    response_headers = {k: v for k, v in resp.headers.items() if k.lower() not in _STRIP_HEADERS}
    print(f"[google-bridge] {request.method} {url} -> {resp.status_code}", flush=True)
    return StreamingResponse(resp.aiter_bytes(), status_code=resp.status_code, headers=response_headers)


@app.api_route("/googleapis/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def google_bridge(path: str, request: Request, _=Depends(verify)):
    return await _google_proxy(GOOGLE_API_BASE, path, request)


@app.api_route("/gauth/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def google_auth_bridge(path: str, request: Request, _=Depends(verify)):
    return await _google_proxy(GOOGLE_AUTH_BASE, path, request)
