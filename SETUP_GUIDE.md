# Setup Guide — NemoClaw Model Router Proxy

End-to-end walkthrough from a fresh WSL2 Ubuntu install to a working proxy serving a NemoClaw sandbox.

Time required: ~30 minutes if dependencies install cleanly.

---

## 0. Prerequisites

Verify you have all of these on the WSL2 host:

```bash
# WSL Ubuntu 22.04+ or similar
uname -a

# Python 3.12+
python3 --version

# uv package manager — install if missing
which uv || curl -LsSf https://astral.sh/uv/install.sh | sh

# systemd user services available
systemctl --user status

# NemoClaw CLI installed
which nemoclaw
```

**Ollama is not required.** The request classifier is RouteLLM's BERT router (a PyTorch model that runs in-process). Ollama is only needed if you configure an Ollama model as one of the tier targets in `litellm_config.yaml`; the default config uses OpenRouter for all tiers.

If any prereqs are missing, install them before proceeding.

---

## 1. Get an OpenRouter API key

1. Sign up at https://openrouter.ai
2. Go to https://openrouter.ai/keys → Create Key
3. Copy the key (starts with `sk-or-v1-...`)
4. Add credits to the account or set the key's spending limit appropriately

You'll paste this in step 5.

---

## 2. Clone the repo and install Python deps

```bash
git clone <repo-url> ~/proxy
cd ~/proxy
uv sync
```

`uv sync` reads `pyproject.toml` and `uv.lock` and installs the exact pinned dependency set into `.venv/`.

Note: do NOT install `litellm[proxy]` — we use LiteLLM as a library, not its standalone server. The extra has unresolvable conflicts.

---

## 3. Source files overview

After cloning, `~/proxy/` contains:

- `proxy.py` — FastAPI proxy + RouteLLM BERT classifier logic
- `store_key.py` — one-shot script to save the OpenRouter key
- `litellm_config.yaml` — tier-to-model mapping and RouteLLM thresholds
- `web-browsing.yaml` — custom NemoClaw network policy preset

See [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) for what each does.

---

## 4. Classifier model (automatic)

The proxy uses RouteLLM's BERT router (`routellm/bert_gpt4_augmented`) for request classification. There is no manual download step — the model is fetched from HuggingFace automatically on first proxy startup.

**First-startup notes:**
- Requires an internet connection for the initial download (~300 MB).
- Subsequent startups load from the local HuggingFace cache (no network required).
- The proxy prints `[proxy] RouteLLM BERT router loaded: routellm/bert_gpt4_augmented` when ready.
- If the download fails (e.g., offline), the proxy starts anyway and falls back to a tools-present heuristic (requests with tools → COMPLEX, without → SIMPLE).

No Ollama installation needed.

---

## 5. Store the OpenRouter API key

Run once. The script writes the key to `~/.nemoclaw/openrouter-key` with 0600 perms:

```bash
mkdir -p ~/.nemoclaw && chmod 700 ~/.nemoclaw
cd ~/proxy && uv run python store_key.py
# (paste the sk-or-v1-... key when prompted; it won't echo)
```

The proxy systemd service reads this file at startup, sets `OPENROUTER_API_KEY`, and never exposes it to the sandbox.

---

## 6. Initialize the runtime state files

```bash
echo "openrouter/anthropic/claude-sonnet-4.6" > ~/.nemoclaw/current-model
echo "manual" > ~/.nemoclaw/routing
chmod 0600 ~/.nemoclaw/current-model ~/.nemoclaw/routing
```

Then drop a `models.json` in `~/.nemoclaw/` (manual-mode model catalog). Example shape:

```json
{
  "openrouter/anthropic/claude-sonnet-4.6": {
    "owned_by": "anthropic",
    "context_window": 200000,
    "max_output_tokens": 8192,
    "is_reasoning": false
  }
}
```

See [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) for the full schema.

---

## 7. Create the systemd user service

`~/.config/systemd/user/nemoclaw-proxy.service`:

First, find your `uv` binary path:

```bash
which uv
# example output: /home/yourname/.local/bin/uv
```

Then create the service file, substituting your actual home path:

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

Replace `YOUR_USERNAME` (both occurrences) with your actual username (run `whoami` if unsure). The `%h` macro in `WorkingDirectory` and `ExecStart` resolves correctly, but the `Environment=PATH` line must be a literal path — systemd does not expand `%h` there.

The full path to `uv` is required because systemd's user environment does not inherit your shell's PATH at service start time.

Enable and start:

```bash
systemctl --user daemon-reload
systemctl --user enable --now nemoclaw-proxy.service
systemctl --user status nemoclaw-proxy.service
```

You should see `Active: active (running)`.

---

## 8. Verify the proxy is healthy

```bash
curl -s http://localhost:4141/health
# Expected: {"status":"ok","routing":"manual","model":"openrouter/anthropic/claude-sonnet-4.6"}

curl -s http://localhost:4141/v1/models -H "Authorization: Bearer $(cat ~/.nemoclaw/proxy-token)" | head -20
# Should list your manual-mode catalog
```

The `proxy-token` file at `~/.nemoclaw/proxy-token` was auto-generated on first startup (43 random bytes, 0600). The sandbox uses this token to authenticate to the proxy.

Optional smoke test of the full chain:

```bash
TOKEN=$(cat ~/.nemoclaw/proxy-token)
curl -s -X POST http://localhost:4141/v1/chat/completions \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"hi"}],"stream":false}' \
  --max-time 30 | head -c 500
```

If you get JSON with content back, the proxy → OpenRouter chain works.

---

## 9. Find the WSL gateway URL the sandbox will use

NemoClaw runs in a container that can't reach `127.0.0.1` on the host. You need the gateway IP.

Try these in order until one returns the health JSON:

```bash
# Option A — the openshell-managed hostname
curl -s http://host.openshell.internal:4141/health

# Option B — WSL gateway IP
GATEWAY=$(ip route show default | awk '{print $3}')
curl -s http://$GATEWAY:4141/health
```

Use whichever URL returned the JSON. That's what you'll give NemoClaw in the next step.

---

## 10. Onboard the NemoClaw sandbox to use the proxy

```bash
COMPATIBLE_API_KEY=$(cat ~/.nemoclaw/proxy-token) \
NEMOCLAW_CONTEXT_WINDOW=1000000 \
NEMOCLAW_MAX_TOKENS=32000 \
NEMOCLAW_AGENT_TIMEOUT=600 \
nemoclaw onboard
```

When prompted:

| Prompt | Answer |
|---|---|
| Sandbox name | choose any short name (e.g. `agent`) — this becomes `<sandbox>` in all `nemoclaw <sandbox> ...` commands |
| Provider type | **Other OpenAI-compatible endpoint** (option 3) |
| Base URL | the URL from step 9 (e.g. `http://host.openshell.internal:4141`, **without** `/v1`) |
| API key | already passed via `COMPATIBLE_API_KEY` env var |
| Model ID | anything (e.g. `nvidia/nemotron-3-super-120b-a12b`) — proxy strips it |

> **Note:** Throughout this guide and the `docs/` files, `<sandbox>` stands for the name you chose here. Substitute it whenever you see `nemoclaw <sandbox> ...`.

The smoke check at the end will route through whatever your `current-model` is (claude-sonnet-4.6 by default). It should pass.

If you've already onboarded and need to update an existing sandbox, see [`docs/OPERATIONS.md`](docs/OPERATIONS.md).

---

## 11. (Optional) Switch to auto-routing

Auto mode hands every request to the LLM classifier, which picks SIMPLE/MEDIUM/COMPLEX/REASONING and routes to the configured tier model:

```bash
curl -s -X POST http://localhost:4141/routing \
  -H "Authorization: Bearer $(cat ~/.nemoclaw/proxy-token)" \
  -H "Content-Type: application/json" \
  -d '{"auto": true}'
```

Tier targets live in `~/proxy/litellm_config.yaml`. Edit and restart the service to change them. See [`docs/ROUTING.md`](docs/ROUTING.md) for tuning.

---

## 12. (Optional) Apply web-browsing policy to the sandbox

If you want the agent to call `web_search`, `web_fetch`, or `browser` tools, the sandbox needs a network egress policy:

```bash
# Just web search (Brave API)
nemoclaw <sandbox> policy-add brave

# Custom allowlist for general browsing (edit the YAML to suit you)
nemoclaw <sandbox> policy-add --from-file ~/proxy/web-browsing.yaml --yes
```

See [`docs/POLICIES.md`](docs/POLICIES.md) for the policy schema and how to extend the allowlist.

---

## 13. Confirm everything end-to-end

Tail the logs in one terminal:

```bash
journalctl --user -u nemoclaw-proxy.service -f
```

Send a message to your NemoClaw agent (Telegram, OpenClaw control UI, or `nemoclaw <sandbox> connect`). You should see:

```
[proxy] mode=auto msgs=N tools=[...] last_user='...'
[proxy] routellm score=0.731 -> COMPLEX
INFO: 172.18.0.2:xxxxx - "POST /v1/chat/completions HTTP/1.1" 200 OK
```

That confirms: proxy received the request, classifier picked a tier, dispatched to OpenRouter, and returned 200 OK.

You're done.

---

## Next steps

- Tune the classifier system prompt → [`docs/ROUTING.md`](docs/ROUTING.md)
- Swap tier models → [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md)
- Add web-fetch domains → [`docs/POLICIES.md`](docs/POLICIES.md)
- Understand the request lifecycle → [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- Debug a 429 or timeout → [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md)
