# Proxy HTTP API Reference

The proxy exposes an OpenAI-compatible chat completions endpoint plus a few control endpoints. All endpoints except `/health` require `Authorization: Bearer <proxy-token>`.

Base URL (from host): `http://localhost:4141`
Base URL (from sandbox): `http://host.openshell.internal:4141`

---

## `GET /health`

**Auth**: none

**Response**:

```json
{
  "status": "ok",
  "routing": "auto",
  "model": "openrouter/anthropic/claude-sonnet-4.6"
}
```

`model` field reflects `~/.nemoclaw/current-model` even when in auto mode (in auto mode, the actual per-request model is picked by the classifier).

---

## `GET /v1/models`

**Auth**: required

Lists the manual-mode catalog from `~/.nemoclaw/models.json`. Used by clients that probe model availability.

**Response**:

```json
{
  "object": "list",
  "data": [
    {"id": "openrouter/anthropic/claude-sonnet-4.6", "object": "model", "owned_by": "anthropic"},
    {"id": "openrouter/google/gemini-2.0-flash",     "object": "model", "owned_by": "google"}
  ]
}
```

---

## `GET /routing`

**Auth**: required

**Response**:

```json
{"auto": true}
```

---

## `POST /routing`

**Auth**: required

Toggle between auto and manual routing.

**Request body**:

```json
{"auto": true}
```

`auto` must be a boolean.

**Response**:

```json
{"auto": true}
```

**Errors**:

- 400 if body isn't `{"auto": true|false}`

Equivalent file write: `echo "auto" > ~/.nemoclaw/routing` (skips auth).

---

## `POST /switch`

**Auth**: required

Sets the manual-mode active model. Only effective when `routing` is `manual`.

**Request body**:

```json
{"model": "openrouter/google/gemini-2.0-flash"}
```

**Response**:

```json
{
  "switched_to": "openrouter/google/gemini-2.0-flash",
  "config": {
    "owned_by": "google",
    "context_window": 1048576,
    "max_output_tokens": 8192,
    "is_reasoning": false
  }
}
```

**Errors**:

- 400 if `model` is not in `~/.nemoclaw/models.json` (and the catalog is non-empty)

Equivalent file write: `echo "<model>" > ~/.nemoclaw/current-model` (skips both auth and catalog check).

---

## `POST /v1/chat/completions`

**Auth**: required

The main endpoint. OpenAI-compatible chat completions. Always streams as Server-Sent Events.

### Request body

OpenAI standard. Examples:

```json
{
  "messages": [
    {"role": "system", "content": "You are helpful."},
    {"role": "user",   "content": "What's 2+2?"}
  ],
  "stream": true,
  "max_tokens": 200,
  "temperature": 0.7
}
```

With tools:

```json
{
  "messages": [...],
  "stream": true,
  "tools": [
    {
      "type": "function",
      "function": {
        "name": "web_search",
        "description": "Search the web",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}
      }
    }
  ]
}
```

### Fields the proxy strips before dispatch

| Field | Why |
|---|---|
| `model` | NemoClaw bakes this at onboarding time; proxy ignores it. NemoClaw issue #733. |
| `stream` | Proxy always streams; we set `stream=True` ourselves to avoid duplicate-kwarg. |

### Fields the proxy passes through unchanged

`messages`, `tools`, `tool_choice`, `temperature`, `top_p`, `max_tokens`, `presence_penalty`, `frequency_penalty`, `stop`, `seed`, `response_format`, `logprobs`, etc.

### Response

`Content-Type: text/event-stream`. Each chunk is an OpenAI-format `chat.completion.chunk`:

```
data: {"id":"...","object":"chat.completion.chunk","model":"google/gemma-4-26b-a4b-it","choices":[{"index":0,"delta":{"content":"Hello"}}]}

data: {"id":"...","object":"chat.completion.chunk","model":"google/gemma-4-26b-a4b-it","choices":[{"index":0,"delta":{"content":" world"}}]}

data: [DONE]
```

The `model` field reflects the **actual** routed model, not the one NemoClaw thinks it requested.

### Routing behavior

Detailed in [`ROUTING.md`](ROUTING.md). Summary:

- **manual mode** → `~/.nemoclaw/current-model` is used.
- **auto mode**:
  - Heartbeat short-circuit (`HEARTBEAT.md`/`HEARTBEAT_OK` in latest user msg) → `tiers.SIMPLE`.
  - Otherwise → local Ollama classifier picks tier → `tiers.<TIER>` from `~/proxy/litellm_config.yaml`.

### Errors

| Code | Meaning |
|---|---|
| 401 | Missing `Authorization` header |
| 403 | Wrong proxy-token |
| 500 | Upstream error from OpenRouter (e.g. 429 rate limit, 401 auth, 403 spending limit). The proxy doesn't retry — error bubbles up to the client. |

---

## Authentication

All authenticated endpoints check:

```
Authorization: Bearer <proxy-token>
```

`proxy-token` lives at `~/.nemoclaw/proxy-token` (0600). It's auto-generated on first proxy startup if missing.

Compare via `secrets.compare_digest` (constant time).

---

## Example sessions

### Switch to auto, send a chat

```bash
TOKEN=$(cat ~/.nemoclaw/proxy-token)

curl -s -X POST http://localhost:4141/routing \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"auto": true}'

curl -s -X POST http://localhost:4141/v1/chat/completions \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"Plan out a python script to parse FASTA files"}], "stream":false}' \
  --max-time 120
```

### Manually pin to a model

```bash
TOKEN=$(cat ~/.nemoclaw/proxy-token)

curl -s -X POST http://localhost:4141/routing -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"auto": false}'

curl -s -X POST http://localhost:4141/switch -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"model": "openrouter/anthropic/claude-sonnet-4.6"}'
```

### Probe with curl as if you were the sandbox

```bash
TOKEN=$(cat ~/.nemoclaw/proxy-token)

# from inside the sandbox, base URL is http://host.openshell.internal:4141
# from the host, http://localhost:4141 works

curl -s -X POST http://localhost:4141/v1/chat/completions \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{
    "messages": [{"role":"user","content":"Search the web for Python 3.13 release notes"}],
    "stream": false,
    "tools": [{
      "type": "function",
      "function": {
        "name": "web_search",
        "description": "Search the web",
        "parameters": {"type":"object","properties":{"query":{"type":"string"}}}
      }
    }]
  }' \
  --max-time 90
```
