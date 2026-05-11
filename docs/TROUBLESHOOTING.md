# Troubleshooting

Common errors and their fixes, in order of how often you'll hit them.

---

## Symptom → cause → fix

### Service is `activating (auto-restart)` and won't reach `active`

```bash
systemctl --user status nemoclaw-proxy.service
journalctl --user -u nemoclaw-proxy.service -n 30
```

Look for the actual error in the journal.

**`status=127`** — `uv` not found in PATH. The systemd user environment doesn't inherit your shell's PATH. Fix by using the full path in `ExecStart=`:

```ini
ExecStart=/home/YOUR_USERNAME/.local/bin/uv run --directory %h/proxy uvicorn proxy:app --host 0.0.0.0 --port 4141
```

Replace `YOUR_USERNAME` with your actual username (`which uv` gives the correct full path).

**`status=203/EXEC`** — same root cause, different systemd error code. Same fix.

**`address already in use`** — another process is on port 4141. Find and kill it:

```bash
fuser -k 4141/tcp
systemctl --user restart nemoclaw-proxy.service
```

This often happens during dev — leftover `uvicorn` from a manual run.

**`ModuleNotFoundError: No module named 'websockets'`** — LiteLLM proxy mode needs websockets. Add it as a regular dep:

```bash
cd ~/proxy && uv add websockets
systemctl --user restart nemoclaw-proxy.service
```

(Avoid `uv add 'litellm[proxy]'` — its full extras have unresolvable conflicts.)

---

### `429 Too Many Requests` from OpenRouter

```
litellm.exceptions.RateLimitError: ... google/gemma-4-31b-it is temporarily rate-limited upstream.
Please retry shortly, or add your own key to accumulate your rate limits
```

Cause: the upstream provider OpenRouter is routing through (e.g. Parasail, Novita) is rate-limiting. Affects free-tier slugs disproportionately.

**Quick fix**: swap to a different model slug for the affected tier. For SIMPLE in particular, `gemma-4-26b-a4b-it` (MoE variant) routes through different providers than `gemma-4-31b-it` (dense) and tends to be less throttled.

Edit `~/proxy/litellm_config.yaml`, restart proxy:

```bash
sed -i 's|gemma-4-31b-it|gemma-4-26b-a4b-it|g' ~/proxy/litellm_config.yaml
systemctl --user restart nemoclaw-proxy.service
```

**Long-term fix**: add OpenRouter key BYOK at https://openrouter.ai/settings/integrations to use your own provider quotas.

---

### `User not found` (401 from OpenRouter)

The `openrouter-key` file is corrupted or wrong. Common cause: the key got written multiple times into the file without overwriting (concatenated to ~292 bytes instead of 73).

```bash
wc -c ~/.nemoclaw/openrouter-key
# should be 73 (sk-or-v1- + 64 hex)
```

If wrong:

```bash
cd ~/proxy && uv run python store_key.py    # rewrites cleanly with 0600
systemctl --user restart nemoclaw-proxy.service
```

---

### `Key limit exceeded (monthly limit)` (403 from OpenRouter)

Your OpenRouter API key has hit its spending limit. Go to https://openrouter.ai/settings/keys and either raise the limit or add credits. No code change needed — restart the proxy after adjusting.

---

### RouteLLM BERT router failed to load

```
[proxy] RouteLLM load failed (non-fatal): ...
```

The BERT router failed to initialize. The proxy continues running but classification falls back to a heuristic: requests with tools → COMPLEX, without → SIMPLE.

Common causes:

1. **No internet on first run** — the `routellm/bert_gpt4_augmented` checkpoint (~300MB) downloads from HuggingFace on first startup. Subsequent startups use the local cache. If the first run was offline, the model is absent.
   ```bash
   # Check HuggingFace cache
   ls ~/.cache/huggingface/hub/ | grep routellm
   ```
   Fix: ensure internet access and restart the proxy.

2. **Missing `routellm` package** — unlikely if you used `uv sync` from the repo, but verify:
   ```bash
   cd ~/proxy && uv run python -c "import routellm; print('ok')"
   ```
   If it fails: `uv sync` to restore the venv.

3. **PyTorch / transformers import error** — the `routellm` package depends on `torch` and `transformers`. These install as transitive deps. If they're missing or corrupt:
   ```bash
   cd ~/proxy && uv sync --reinstall
   systemctl --user restart nemoclaw-proxy.service
   ```

---

### Classifier timeouts

```
[proxy] routellm failed: TimeoutError() -> defaulting COMPLEX
```

The RouteLLM BERT inference didn't complete within 5 seconds. Causes:

1. **CPU contention** — another heavy process is competing for CPU. The proxy runs BERT in a `ThreadPoolExecutor(max_workers=2)`, so up to 2 calls can queue without blocking the event loop. Under very high burst traffic (>2 concurrent requests), additional calls queue until a thread is free.
2. **HuggingFace download in progress** — on first startup, the BERT model downloads to the local cache. Inference calls that arrive during this window will time out. Wait for the proxy log to print `RouteLLM BERT router loaded:` before testing.
3. **Model not loaded** — if the BERT router failed to load at startup (see next section), every request falls back to the heuristic immediately (no timeout).

**Diagnosis**:

```bash
journalctl --user -u nemoclaw-proxy.service -n 50 | grep -E "routellm|BERT"
```

**Fixes**:

- Restart the proxy to get a clean BERT load: `systemctl --user restart nemoclaw-proxy.service`
- If timeouts persist under normal load, switch to manual mode as a stable fallback: `echo "manual" > ~/.nemoclaw/routing`
- The timeout (5s) is hardcoded in `proxy.py` via `asyncio.wait_for(..., timeout=5.0)`. Increase it if you're on very constrained hardware.

### Inference timeout (agent goes silent on Telegram)

```
[agent/embedded] embedded run timeout ... error=LLM request timed out. rawError=503 "inference service unavailable"
```

The cloud model returned a 503 or didn't respond within OpenClaw's 10-minute timeout. Common cause: the tier model's OpenRouter upstream is down or rate-limiting.

**Quick fix**: switch routing to manual and pin to a reliable model:

```bash
TOKEN=$(cat ~/.nemoclaw/proxy-token)
curl -s -X POST http://localhost:4141/routing -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"auto": false}'
curl -s -X POST http://localhost:4141/switch -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"model": "openrouter/google/gemini-2.5-pro-preview-05-06"}'
```

**Permanent fix**: swap the failing tier model in `litellm_config.yaml`, then restart the proxy. The MEDIUM tier has historically been the most unstable — `openrouter/deepseek/deepseek-v4-pro` replaced `nemotron-3-super-120b-a12b` for this reason.

---

### Web search isn't working

The agent runs `web_search`, says "I searched but found no results" — but you know there should be results.

**Diagnosis ladder**:

1. **Are tools arriving in the proxy request?** Check journal:
   ```bash
   journalctl --user -u nemoclaw-proxy.service -n 50 | grep -A1 last_user | grep tools
   ```
   You should see `tools=['web_search', ...]`. If `tools=None`, the agent isn't sending tools — that's a NemoClaw configuration issue, not a proxy issue.

2. **Is the request landing on a tool-capable model?**
   ```bash
   journalctl --user -u nemoclaw-proxy.service -n 50 | grep "routellm score"
   ```
   If the classifier picked SIMPLE → gemma-4-26b, the small model may not reliably emit `tool_calls`. Tune the classifier (see [`ROUTING.md`](ROUTING.md)) so tool requests escalate to COMPLEX.

3. **Is the `brave` policy applied?**
   ```bash
   nemoclaw <sandbox> policy-list | grep brave
   ```
   `●` = applied (good), `○` = not applied. Apply it:
   ```bash
   nemoclaw <sandbox> policy-add brave --yes
   ```

4. **For `web_fetch`/`browser`**: those need broader egress beyond Brave Search. Apply the `web-browsing` custom preset:
   ```bash
   nemoclaw <sandbox> policy-add --from-file ~/proxy/web-browsing.yaml --yes
   ```

---

### `web_fetch` says blocked / connection refused

The target domain isn't in the `web-browsing` allowlist. NemoClaw policies are deny-by-default for unlisted hosts.

```bash
# add to ~/proxy/web-browsing.yaml under endpoints:
- { host: "*.target-site.com", port: 443, access: full }

# re-apply
nemoclaw <sandbox> policy-add --from-file ~/proxy/web-browsing.yaml --yes
```

Bare `*` and TLD wildcards (`*.com`) are not allowed by the policy validator. Anchor to a real domain.

---

### Heartbeats keep retrying / agent stuck in retry loop

OpenClaw's heartbeat fires every 30 minutes. When it fails (e.g. SIMPLE-tier 429), the agent retries — sometimes many times in quick succession.

**Diagnosis**: look for repeated 500s with the same `last_user` heartbeat content:

```bash
journalctl --user -u nemoclaw-proxy.service -n 100 | grep -E "heartbeat|HTTP.*500"
```

**Fix**: address the underlying error (usually a 429 — see "429 Too Many Requests" above).

---

### Classifier picks the wrong tier consistently

Cause: the BERT router's score for this type of prompt falls outside the expected range.

**Diagnose**: find the `routellm score=` line for the problematic prompt in the journal:

```bash
journalctl --user -u nemoclaw-proxy.service -n 200 | grep "routellm score"
# [proxy] routellm score=0.312 -> SIMPLE
```

If the score is consistently wrong for a prompt type, options in order of effort:

1. **Adjust thresholds** — if COMPLEX prompts are scoring 0.55-0.60, lower `medium_complex` from 0.60 to 0.50 in `litellm_config.yaml`. Restart proxy. See [`ROUTING.md`](ROUTING.md) for guidance.
2. **Switch to manual routing** for the session — pin to the model you know is appropriate: `echo "openrouter/anthropic/claude-sonnet-4.6" > ~/.nemoclaw/current-model && echo "manual" > ~/.nemoclaw/routing`
3. **Swap the BERT checkpoint** — try a different RouteLLM-compatible checkpoint if the current one systematically misclassifies your workload type. See [`ROUTING.md`](ROUTING.md).

---

### Agent reports its model as "nemotron-3-super-120b" but logs show llama/gemma

This is **not a bug**. The agent's TUI/metadata shows the model ID baked in at NemoClaw onboarding. The proxy strips that field on every request and silently substitutes its own choice. The agent itself, given a system prompt that says "you are X", will roleplay as X — even if the actual backend is something else.

To see what really answered: check `journalctl --user -u nemoclaw-proxy.service` for `routellm score=... -> <TIER>` lines.

---

### `nemoclaw onboard` says "session already in progress"

There's a stale `~/.nemoclaw/onboard.lock` file. Check if the PID is alive:

```bash
cat ~/.nemoclaw/onboard.lock
ps -p <pid_from_file>
```

If the process is dead:

```bash
rm ~/.nemoclaw/onboard.lock
nemoclaw onboard
```

---

### Proxy works for `localhost` but sandbox can't reach it

The sandbox container can't see the host's `127.0.0.1`. Use the WSL gateway URL:

```bash
# Option A
curl -s http://host.openshell.internal:4141/health

# Option B
GATEWAY=$(ip route show default | awk '{print $3}')
curl -s http://$GATEWAY:4141/health
```

Whichever returns the JSON is what NemoClaw needs. If both fail from inside the sandbox, the proxy is binding wrong:

```bash
ss -tlnp | grep 4141
# expect: 0.0.0.0:4141
```

If it's binding to `127.0.0.1:4141`, fix the systemd `ExecStart=` to use `--host 0.0.0.0`.

---

### Ollama not responding

> **Note**: Ollama is only needed if you have configured an `ollama/...` model slug as one of the tier targets in `litellm_config.yaml`. The default config uses OpenRouter for all tiers and does not require Ollama.

```bash
curl -s http://localhost:11434/api/version
```

Should return `{"version":"..."}`. If not:

```bash
systemctl status ollama          # system service
# or
systemctl --user status ollama   # user service

systemctl restart ollama         # whichever applies
```

If port 11434 is in use by something else: kill it, or run Ollama on a different port and update `OLLAMA_BASE` in `proxy.py`.

---

### Want to start over

```bash
systemctl --user stop nemoclaw-proxy.service
nemoclaw <sandbox> destroy --yes        # nuke the sandbox
rm -rf ~/proxy/.venv                 # rebuild the venv
cd ~/proxy && uv sync
systemctl --user start nemoclaw-proxy.service
# RouteLLM BERT loads from HuggingFace cache on next startup
nemoclaw onboard                     # fresh sandbox
```

State files in `~/.nemoclaw/` (proxy-token, current-model, routing, models.json, openrouter-key) survive a sandbox destroy. Delete them only if you want a fully clean reset.

The HuggingFace model cache (`~/.cache/huggingface/`) is unaffected. The BERT model does not need to re-download after a venv rebuild.
