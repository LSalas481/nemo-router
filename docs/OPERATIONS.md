# Daily Operations

Things you'll do regularly: view logs, restart, swap models, change routing, rotate keys, debug.

> `<sandbox>` throughout this file is the name you gave the NemoClaw sandbox at onboarding time. Substitute your actual name (run `nemoclaw list` to see it).

---

## Service control

```bash
# status
systemctl --user status nemoclaw-proxy.service

# start / stop / restart
systemctl --user start    nemoclaw-proxy.service
systemctl --user stop     nemoclaw-proxy.service
systemctl --user restart  nemoclaw-proxy.service

# enable on boot (already done at setup)
systemctl --user enable   nemoclaw-proxy.service
systemctl --user disable  nemoclaw-proxy.service
```

---

## Logs

The single most useful command:

```bash
journalctl --user -u nemoclaw-proxy.service -f
```

This streams everything: tier decisions, BERT scores, classifier failures, HTTP statuses, errors. Each auto-mode request emits at least three lines:

```
[proxy] mode=auto msgs=12 tools=['web_search', ...] last_user='...'
[proxy] routellm score=0.731 -> COMPLEX
INFO:     172.18.0.2:xxxxx - "POST /v1/chat/completions HTTP/1.1" 200 OK
```

Useful filters:

```bash
# only routing decisions
journalctl --user -u nemoclaw-proxy.service -n 200 | grep "routellm score\|heartbeat"

# only errors
journalctl --user -u nemoclaw-proxy.service -n 500 | grep -iE "Error|Exception|Traceback|FAILED|429|500"

# what tier picked for the last hour
journalctl --user -u nemoclaw-proxy.service --since "1 hour ago" | grep "routellm score" | grep -oE '\-> [A-Z]+' | sort | uniq -c
```

---

## Health & smoke tests

```bash
# proxy alive?
curl -s http://localhost:4141/health
# {"status":"ok","routing":"auto","model":"openrouter/anthropic/claude-sonnet-4.6"}

# real completion through the proxy
TOKEN=$(cat ~/.nemoclaw/proxy-token)
curl -s -X POST http://localhost:4141/v1/chat/completions \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"hi"}],"stream":false}' \
  --max-time 60 | grep -oE '"model":"[^"]+"' | head -1

# what models does the proxy advertise (manual catalog)
curl -s http://localhost:4141/v1/models -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

---

## Switching routing modes

```bash
TOKEN=$(cat ~/.nemoclaw/proxy-token)

# auto — classifier decides
curl -s -X POST http://localhost:4141/routing -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"auto": true}'

# manual — pin to current-model
curl -s -X POST http://localhost:4141/routing -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"auto": false}'

# direct file write also works (no auth needed)
echo "auto"   > ~/.nemoclaw/routing
echo "manual" > ~/.nemoclaw/routing
```

No restart — the proxy reads `~/.nemoclaw/routing` on every request.

---

## Switching models (manual mode)

```bash
TOKEN=$(cat ~/.nemoclaw/proxy-token)

# via API
curl -s -X POST http://localhost:4141/switch -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"model": "openrouter/google/gemini-2.0-flash"}'

# direct file write
echo "openrouter/google/gemini-2.0-flash" > ~/.nemoclaw/current-model
```

If you `/switch` to a model not in `~/.nemoclaw/models.json`, the API returns 400. The file write bypasses that check (intentional escape hatch).

---

## Swapping a tier model (auto mode)

Edit `~/proxy/litellm_config.yaml`:

```yaml
complexity_router_config:
  tiers:
    SIMPLE:    openrouter/google/gemma-4-26b-a4b-it
    MEDIUM:    openrouter/nvidia/nemotron-3-super-120b-a12b
    COMPLEX:   openrouter/anthropic/claude-sonnet-4.6      # ← changed from minimax
    REASONING: openrouter/google/gemini-3.1-pro-preview
```

Then restart so the proxy re-reads:

```bash
systemctl --user restart nemoclaw-proxy.service
```

Verify in logs:

```bash
journalctl --user -u nemoclaw-proxy.service --since "30 seconds ago" | grep "tiers loaded"
```

---

## Adding a new model to manual catalog

Edit `~/.nemoclaw/models.json`:

```json
{
  "openrouter/google/gemini-2.0-flash": {
    "owned_by": "google",
    "context_window": 1048576,
    "max_output_tokens": 8192,
    "is_reasoning": false
  }
}
```

No restart — the proxy reads the file on every `/switch` and `/v1/models` call. Only relevant for manual mode.

---

## Rotating credentials

### OpenRouter API key

```bash
cd ~/proxy && uv run python store_key.py
# paste the new key when prompted
systemctl --user restart nemoclaw-proxy.service   # picks up new key at startup
```

The sandbox doesn't need to be reconfigured; only the proxy reads the key.

### Internal proxy-token

```bash
rm ~/.nemoclaw/proxy-token
systemctl --user restart nemoclaw-proxy.service   # auto-generates new 0600 token
COMPATIBLE_API_KEY=$(cat ~/.nemoclaw/proxy-token) nemoclaw onboard
# (re-onboard NemoClaw with the new token)
```

---

## NemoClaw sandbox operations

```bash
# basic status
nemoclaw <sandbox> status

# health diagnostics
nemoclaw <sandbox> doctor

# follow sandbox logs
nemoclaw <sandbox> logs --follow

# shell into the sandbox
nemoclaw <sandbox> connect

# rebuild sandbox after agent version update
nemoclaw <sandbox> rebuild

# destroy and start fresh (last resort)
nemoclaw <sandbox> destroy --yes
nemoclaw onboard
```

### Adding/removing network policies

```bash
nemoclaw <sandbox> policy-list                                       # see what's applied
nemoclaw <sandbox> policy-add brave --yes                            # add a built-in preset
nemoclaw <sandbox> policy-add --from-file ~/proxy/web-browsing.yaml  # add custom
nemoclaw <sandbox> policy-remove brave --yes                         # remove a preset
```

---

## Re-onboarding the sandbox

If you change the proxy's port, base URL, or rotate the proxy-token, NemoClaw needs to re-onboard:

```bash
# clear any stale lock first
[ -f ~/.nemoclaw/onboard.lock ] && rm ~/.nemoclaw/onboard.lock

COMPATIBLE_API_KEY=$(cat ~/.nemoclaw/proxy-token) \
NEMOCLAW_CONTEXT_WINDOW=1000000 \
NEMOCLAW_MAX_TOKENS=32000 \
NEMOCLAW_AGENT_TIMEOUT=600 \
nemoclaw onboard
```

You'll be asked if you want to update an existing sandbox or create new. For routing changes, update the existing one.

---

## Swapping the BERT classifier checkpoint

The checkpoint is declared in `litellm_config.yaml`:

```yaml
routellm_checkpoint: routellm/bert_gpt4_augmented
```

To swap to a different RouteLLM-compatible checkpoint:

```bash
# Edit the checkpoint slug in litellm_config.yaml
nano ~/proxy/litellm_config.yaml

systemctl --user restart nemoclaw-proxy.service
# New checkpoint downloads from HuggingFace on startup (~300MB for bert_gpt4_augmented)

journalctl --user -u nemoclaw-proxy.service --since "60 seconds ago" | grep "BERT router"
# [proxy] RouteLLM BERT router loaded: routellm/your-checkpoint
```

---

## Live monitoring

For a tighter view than `journalctl`:

```bash
# count of requests per tier in the last hour
journalctl --user -u nemoclaw-proxy.service --since "1 hour ago" \
  | grep "routellm score" \
  | awk '{print $NF}' | sort | uniq -c

# error rate
journalctl --user -u nemoclaw-proxy.service --since "1 hour ago" \
  | grep -cE "HTTP/1.1\" 5"

# heartbeat tick frequency
journalctl --user -u nemoclaw-proxy.service --since "1 hour ago" \
  | grep -c "heartbeat short-circuit"
```

---

## Backup / disaster recovery

What to back up if you want to rebuild on a new machine:

| File | Why |
|---|---|
| `~/proxy/proxy.py` | Source — and any classifier customizations |
| `~/proxy/litellm_config.yaml` | Tier targets + tuning |
| `~/proxy/web-browsing.yaml` | Custom policy allowlist |
| `~/proxy/pyproject.toml` + `uv.lock` | Reproduce the exact deps |
| `~/.nemoclaw/openrouter-key` | The key itself (or just store_key.py + memory) |
| `~/.nemoclaw/models.json` | Manual catalog |
| `~/.config/systemd/user/nemoclaw-proxy.service` | Service unit |

The `proxy-token` will auto-regenerate; just re-onboard NemoClaw with the new value.

---

## Stopping the live-feed Monitor (if started by Claude)

If a Claude Code session set up a `Monitor` on the proxy logs:

```bash
# from the same Claude session: TaskStop
# or kill the journalctl process directly:
ps aux | grep "journalctl --user -u nemoclaw-proxy" | grep -v grep | awk '{print $2}' | xargs -r kill
```
