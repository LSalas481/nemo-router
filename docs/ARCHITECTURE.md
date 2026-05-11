# Architecture

## High-level

```
┌─ NemoClaw sandbox ──┐    ┌─ proxy:4141 (FastAPI) ──────────────────────────┐    ┌─ OpenRouter ─┐
│  agent (OpenClaw)   │ →  │  1. verify proxy-token                          │ →  │  cloud model │
│  emits tools array  │    │  2. strip baked model field                     │    └──────────────┘
│  + messages         │    │  3. heartbeat short-circuit → synthetic reply   │              ↑
│                     │    │  4. else: classify via RouteLLM BERT (in-proc)  │              │
│                     │    │  5. dispatch to tier target                     │              │
│                     │    │  6. stream response back as SSE                 │              │
└─────────────────────┘    └─────────────────────────────────────────────────┘              │
                                          ↓                                                 │
                            ┌─ RouteLLM BERTRouter (in-process) ─┐                         │
                            │  routellm/bert_gpt4_augmented       │                         │
                            │  returns float score 0-1            │                         │
                            │  ThreadPoolExecutor(max_workers=2)  │                         │
                            └─────────────────────────────────────┘                         │
                                                                                            │
                                                         proxy uses litellm.acompletion() ──┘
```

Single process: the proxy embeds LiteLLM as a Python library and runs the RouteLLM BERT router in a thread pool. There is **no** separate `litellm proxy` server (the `litellm[proxy]` extra has dependency conflicts and isn't needed — we only use the `litellm.acompletion` API) and **no** Ollama sidecar for classification.

## Request lifecycle

For an inbound `POST /v1/chat/completions`:

1. **Auth** — `verify()` checks `Authorization: Bearer <proxy-token>` against `~/.nemoclaw/proxy-token`.
2. **Strip baked model** — `body.pop("model")`. NemoClaw bakes a model ID at onboarding; the proxy ignores it.
3. **Strip stream flag** — `body.pop("stream")` to avoid duplicate-kwarg errors when we set `stream=True` ourselves.
4. **Read messages** — pop the messages array; identify the latest user message.
5. **Routing decision**:
   - If `routing` file = `manual` → use `current-model` directly, optionally apply `models.json` constraints.
   - If `routing` file = `auto`:
     - Heartbeat short-circuit: if `last_user` contains `HEARTBEAT.md` or `HEARTBEAT_OK`, return a synthetic SSE response (`HEARTBEAT_OK`) immediately — no model call, no classifier.
     - Otherwise: call `classify_request()` → `BERTRouter.calculate_strong_win_rate(last_user)` runs in `ThreadPoolExecutor` with 5s timeout → float score mapped to tier → look up target model in `tiers_map`.
6. **Build kwargs** — pass through everything else in the body (tools, temperature, max_tokens, etc.). For Ollama targets, set `api_base=http://localhost:11434`.
7. **Call `litellm.acompletion()`** — streams tokens.
8. **Wrap as SSE** — each chunk → `data: {chunk_json}\n\n`. Terminator: `data: [DONE]\n\n`.

Sequence diagram (auto mode, no heartbeat):

```
Sandbox    Proxy           BERTRouter      OpenRouter
   │  POST   │                │                  │
   │────────→│                │                  │
   │         │ classify()     │                  │
   │         │───────────────→│                  │
   │         │  score=0.91    │                  │
   │         │←───────────────│                  │
   │         │  → REASONING   │                  │
   │         │ acompletion()                     │
   │         │──────────────────────────────────→│
   │         │                  streaming chunks │
   │         │←──────────────────────────────────│
   │  SSE    │                                   │
   │←────────│                                   │
```

## File responsibilities

```
~/proxy/
├── proxy.py                    FastAPI app, routing logic, classifier function, SSE wrapping, Google bridge routes
├── google_bridge.py            Standalone Google API relay (port 4143); proxies /googleapis/* and /gauth/*
├── store_key.py                One-shot script: prompts for OpenRouter key, writes 0600 to ~/.nemoclaw/openrouter-key
├── litellm_config.yaml         Tier-to-model map (SIMPLE/MEDIUM/COMPLEX/REASONING) read at proxy startup
├── web-browsing.yaml           Custom NemoClaw network policy: general web browsing allowlist
├── google-api.yaml             Custom NemoClaw network policy: Google API endpoints (googleapis.com, oauth2.googleapis.com)
├── google-bridge-policy.yaml   Custom NemoClaw network policy: SSRF bypass for host.openshell.internal:4143
├── pyproject.toml              uv-managed Python dependencies
└── uv.lock                     Lockfile

~/.config/systemd/user/
├── nemoclaw-proxy.service          Inference proxy (port 4141)
└── nemoclaw-google-bridge.service  Google API bridge (port 4143)```

~/.nemoclaw/
├── proxy-token            Internal auth token (auto-generated on first proxy startup, 0600)
├── openrouter-key         OpenRouter API key (written by store_key.py, 0600)
├── current-model          Active model in manual mode (one line, no trailing newline matters because proxy strips)
├── routing                "auto" or "manual" (one word)
├── models.json            Manual-mode catalog: per-model metadata for max_tokens caps and reasoning detection
├── sandboxes.json         NemoClaw's sandbox state (do not edit by hand)
└── onboard-session.json   NemoClaw's onboarding session state

~/.config/systemd/user/
└── nemoclaw-proxy.service  systemd user service unit
```

## Why no separate LiteLLM proxy server?

The original plan called for `litellm proxy` running on `:4000` and the FastAPI proxy on `:4141` forwarding to it. We dropped the second service for three reasons:

1. **`litellm[proxy]` extra has unresolvable version conflicts** with the rest of the deps when installed via `uv add`. Multiple attempts to install it failed.
2. **No second-process value** — we don't use any feature unique to the standalone proxy server (no team management, no key rotation UI, no BYOK routing inside LiteLLM's config). LiteLLM's library API (`acompletion`) is enough.
3. **Operational simplicity** — one service to start, one process to monitor, one log stream to follow.

`litellm_config.yaml` still exists because it's a clean place to declare tier targets and RouteLLM thresholds. The proxy reads it at startup; LiteLLM's `Router` class is **not used** (we call `litellm.acompletion` directly).

## Why RouteLLM's BERT router instead of LiteLLM's heuristic?

LiteLLM's keyword-based complexity router was tested and failed on:

- **Long conversation history** — accumulates "code/technical/multi-step" signals from past turns and inflates the score even when the latest user intent is trivial.
- **Telegram/control-UI envelope JSON** — metadata like `chat_id`, `sender`, `message_id` mis-weights the heuristic.
- **Planning prompts without explicit "step by step" markers** — "Plan out a script to classify DNA introns and exons" scored SIMPLE because the verb `plan` wasn't in the heuristic's reasoning-marker list.

RouteLLM's BERT router (`bert_gpt4_augmented`) is a fine-tuned classifier that predicts whether a strong model (GPT-4-class) would be preferred over a weak model. It was trained on routing preference data and generalises better than keyword matching. It runs in-process via `ThreadPoolExecutor`, requires no network at inference time, and adds ~50-200ms latency on CPU.

## Security model

| Property | Mechanism |
|---|---|
| OpenRouter key never reaches the sandbox | Key lives in `~/.nemoclaw/openrouter-key` (0600) on the host. The systemd service reads it at startup, sets `OPENROUTER_API_KEY` env var. Key is not on any wire the sandbox can observe. |
| Only the sandbox can call the proxy | `~/.nemoclaw/proxy-token` (0600) is required for every endpoint except `/health`. Auto-generated on first startup. |
| LiteLLM upstream calls go directly host → OpenRouter | No intermediate process; minimizes attack surface. |
| Sandbox can't reach arbitrary internet | NemoClaw's network policies are deny-by-default. Web browsing requires explicit `policy-add brave` plus a custom allowlist preset (see [`POLICIES.md`](POLICIES.md)). |

## What runs where

| Component | Process | Port | Purpose |
|---|---|---|---|
| FastAPI proxy | `nemoclaw-proxy.service` (systemd user unit) | 4141 | Inference router + RouteLLM BERT classifier + Google API bridge (`/googleapis/`, `/gauth/`) |
| Google bridge | `nemoclaw-google-bridge.service` (systemd user unit) | 4143 | Standalone HTTP→HTTPS relay for Google APIs; reachable by sandbox via `host.openshell.internal:4143` |
| RouteLLM BERT | in-process (thread pool inside proxy) | n/a | Request classifier; loads `routellm/bert_gpt4_augmented` from HuggingFace cache at startup |
| Ollama | system service (optional) | 11434 | Only needed if a tier model is configured as an `ollama/...` slug |
| NemoClaw sandbox runtime | `nemoclaw <sandbox>` | n/a | The agent container; reaches proxy via `host.openshell.internal:4141` |
| OpenRouter | external | 443 | Cloud-hosted tier targets |
| cloudflared | background process (PID tracked by nemoclaw) | n/a | Tunnel for outbound HTTPS from sandbox; installed to `~/.local/bin/cloudflared` |
