# Configuration

Every config file in the system, what it controls, and how to edit it safely.

---

## `~/proxy/litellm_config.yaml`

Read at proxy startup. Defines the four tier targets, the RouteLLM BERT checkpoint, and the score thresholds used to map classifier output to a tier.

```yaml
model_list:
  - model_name: auto
    litellm_params:
      model: auto_router/complexity_router
      complexity_router_config:
        tiers:
          SIMPLE:    openrouter/google/gemma-4-26b-a4b-it
          MEDIUM:    openrouter/deepseek/deepseek-v4-pro
          COMPLEX:   openrouter/minimax/minimax-m2.7
          REASONING: openrouter/google/gemini-3.1-pro-preview
        heartbeat_model: openrouter/google/gemma-4-26b-a4b-it  # unused since heartbeats now return synthetic reply
        routellm_checkpoint: routellm/bert_gpt4_augmented      # HuggingFace model ID
        routellm_thresholds:
          simple_medium: 0.35    # score < 0.35 → SIMPLE
          medium_complex: 0.60   # score 0.35–0.60 → MEDIUM
          complex_reasoning: 0.85 # score 0.60–0.85 → COMPLEX; ≥ 0.85 → REASONING
        tier_boundaries:         # vestigial — required by YAML schema but not read by proxy code
          simple_medium: 0.55
          medium_complex: 0.75
          complex_reasoning: 0.92
      complexity_router_default_model: openrouter/google/gemma-4-26b-a4b-it

  # Tier model declarations kept for reference; not used by proxy routing logic.
  - model_name: openrouter/google/gemma-4-26b-a4b-it
    ...
```

**To swap a tier model:** edit the slug under `tiers`, then `systemctl --user restart nemoclaw-proxy.service`. The proxy re-reads this file on startup.

**To tune routing thresholds:** adjust `routellm_thresholds` values (0.0–1.0). Higher thresholds push more traffic toward cheaper tiers. Restart proxy after editing.

**To swap the BERT checkpoint:** change `routellm_checkpoint` to any compatible RouteLLM HuggingFace checkpoint. Restart proxy; the new model downloads on next startup.

---

## `~/.nemoclaw/current-model`

Single line: the active model in manual routing mode. Ignored when `routing` is set to `auto`.

```
openrouter/anthropic/claude-sonnet-4.6
```

**To change:** `echo "openrouter/google/gemini-2.0-flash" > ~/.nemoclaw/current-model`. The proxy reads this file on **every** request — no restart needed.

---

## `~/.nemoclaw/routing`

Single word: `auto` or `manual`. Controls whether the LLM classifier is used.

```
auto
```

**To toggle:**

```bash
# via API (canonical)
curl -s -X POST http://localhost:4141/routing \
  -H "Authorization: Bearer $(cat ~/.nemoclaw/proxy-token)" \
  -H "Content-Type: application/json" \
  -d '{"auto": true}'

# or direct file write (bypasses auth)
echo "auto" > ~/.nemoclaw/routing
```

Read on every request — no restart needed.

---

## `~/.nemoclaw/models.json`

Manual-mode model catalog. Keys are model slugs; values are metadata used by the proxy for response shaping.

```json
{
  "openrouter/anthropic/claude-sonnet-4.6": {
    "owned_by": "anthropic",
    "context_window": 200000,
    "max_output_tokens": 8192,
    "is_reasoning": false
  },
  "openrouter/google/gemini-2.5-pro-preview-05-06": {
    "owned_by": "google",
    "context_window": 1048576,
    "max_output_tokens": 32000,
    "is_reasoning": true
  }
}
```

| Field | Effect |
|---|---|
| `context_window` | Informational; not actively enforced (NemoClaw caps at onboard time) |
| `max_output_tokens` | Hard ceiling on `max_tokens` in outgoing requests (manual mode only) |
| `is_reasoning` | If true: bumps `max_tokens` to ≥8192 when caller asks for <4096; preserves `thinking` field. If false: strips any `thinking` field from the request. |
| `owned_by` | Reported by `/v1/models` endpoint |

**Catalog only affects manual mode**. In auto mode, tier dispatch and request shaping happen via LiteLLM directly.

---

## `~/.nemoclaw/openrouter-key`

The OpenRouter API key. 0600 perms. Format: a single key string, exactly 73 chars (sk-or-v1- + 64 hex).

**Set or rotate:**

```bash
cd ~/proxy && uv run python store_key.py
# paste new key
systemctl --user restart nemoclaw-proxy.service
```

**Never** edit this file by hand — `store_key.py` ensures correct length, no trailing newline, and 0600 perms. (Earlier in this project, multiple key writes accidentally appended instead of overwriting; the script protects against that.)

The systemd service reads this file at startup and sets `OPENROUTER_API_KEY`. The sandbox never sees it.

---

## `~/.nemoclaw/proxy-token`

Internal authentication token. 0600 perms. Auto-generated on first proxy startup (43 random URL-safe bytes).

The sandbox uses this as `COMPATIBLE_API_KEY` during onboarding. Inside the proxy, every endpoint except `/health` checks `Authorization: Bearer <token>`.

**To rotate:**

```bash
rm ~/.nemoclaw/proxy-token
systemctl --user restart nemoclaw-proxy.service
# new token auto-generated; re-onboard NemoClaw with the new value:
COMPATIBLE_API_KEY=$(cat ~/.nemoclaw/proxy-token) nemoclaw onboard
```

---

## `proxy.py` constants

These are top-of-file constants you may want to tune. Edit the file then `systemctl --user restart nemoclaw-proxy.service`.

```python
OLLAMA_BASE = "http://localhost:11434"           # Ollama API endpoint (only used when a tier model is an ollama/... slug)
TIER_NAMES = ("SIMPLE", "MEDIUM", "COMPLEX", "REASONING")
_thread_pool = ThreadPoolExecutor(max_workers=2) # max concurrent BERT inference calls
```

| Knob | Tradeoff |
|---|---|
| `OLLAMA_BASE` | Change if Ollama runs on a non-default port (rare). Only relevant when a tier model uses an `ollama/...` slug. |
| `ThreadPoolExecutor(max_workers=2)` | 2 concurrent BERT calls. Increase only if you want lower queueing latency under burst traffic; each call loads the same model into the same thread pool. |

The BERT checkpoint and routing thresholds are in `litellm_config.yaml` (see above), not in `proxy.py`.

---

## Heartbeat short-circuit pattern

In `proxy.py` chat handler:

```python
if "HEARTBEAT.md" in last_user or "HEARTBEAT_OK" in last_user:
    # return synthetic SSE — no model call at all
```

When a heartbeat is detected, the proxy constructs and returns a synthetic streaming response containing `HEARTBEAT_OK` directly, without calling any model. This costs zero latency and zero cloud spend. To extend or change the patterns, edit the `if` condition. Keep matches narrow — false positives skip both the classifier and any cloud call.

---

## `~/proxy/web-browsing.yaml`

Optional — only needed if you want the agent's `web_fetch`/`browser` tools to reach websites. Custom NemoClaw policy preset format.

See [`POLICIES.md`](POLICIES.md) for schema and how to extend.

---

## `~/.config/systemd/user/nemoclaw-proxy.service`

The systemd unit file. Anatomy:

```ini
[Unit]
Description=NemoClaw Inference Proxy
After=network.target

[Service]
ExecStart=/home/YOUR_USERNAME/.local/bin/uv run --directory %h/proxy uvicorn proxy:app --host 0.0.0.0 --port 4141
WorkingDirectory=%h/proxy
Restart=on-failure
RestartSec=5
Environment=PATH=/home/YOUR_USERNAME/.local/bin:/usr/local/bin:/usr/bin:/bin

[Install]
WantedBy=default.target
```

Replace `YOUR_USERNAME` (both occurrences) with your actual username. Use `which uv` to confirm the full path.

Key points:

- **Full path to `uv` is required** — systemd's user environment doesn't inherit your shell's PATH at the time it resolves `ExecStart`.
- **`Environment=PATH=...`** must be a literal path — systemd does not expand `%h` there.
- **No DBUS env var** — we don't use gnome-keyring; key storage is file-based.
- **`Host 0.0.0.0`** — must bind to all interfaces so the sandbox container can reach it via `host.openshell.internal`.

After editing: `systemctl --user daemon-reload && systemctl --user restart nemoclaw-proxy.service`.

---

## What you should NOT edit by hand

| File | Why |
|---|---|
| `~/.nemoclaw/sandboxes.json` | Managed by `nemoclaw` CLI. Editing can corrupt sandbox state. |
| `~/.nemoclaw/onboard-session.json` | Managed by `nemoclaw onboard` flow. |
| `~/.nemoclaw/onboard.lock` | If stale (process dead), delete it; otherwise leave alone. |
| `~/proxy/uv.lock` | Managed by `uv add` / `uv remove`. |
| `~/proxy/.venv/` | Managed by `uv`. |
