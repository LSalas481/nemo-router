# Routing & Classifier

How the RouteLLM BERT router picks tiers, how thresholds work, and how to tune routing behavior.

---

## The decision flow

```
request arrives
   │
   ├─ routing == "manual"?  → use ~/.nemoclaw/current-model directly. END.
   │
   └─ routing == "auto"
         │
         ├─ HEARTBEAT.md / HEARTBEAT_OK in last_user?
         │     → return synthetic HEARTBEAT_OK reply (no model call). END.
         │
         └─ classify_request(last_user, tools_present)
               → BERTRouter.calculate_strong_win_rate(last_user[:2000])
               → float score 0-1 (runs in ThreadPoolExecutor, 5s timeout)
               → _score_to_tier(score) → SIMPLE / MEDIUM / COMPLEX / REASONING
               → look up in tiers_map → dispatch to OpenRouter
```

The BERT router is **the only component making routing decisions** in auto mode. If it times out or fails to load, the proxy falls back to a simple heuristic: COMPLEX if the request has tools, SIMPLE otherwise.

---

## Tier definitions

| Tier | Intended use | Default target |
|---|---|---|
| **SIMPLE** | Low-complexity requests — the BERT router assigns a low strong-win-rate score | `openrouter/google/gemma-4-26b-a4b-it` |
| **MEDIUM** | Moderate requests — explanations, summaries, straightforward code | `openrouter/deepseek/deepseek-v4-pro` |
| **COMPLEX** | High-complexity requests and **any request requiring tool use** | `openrouter/minimax/minimax-m2.7` |
| **REASONING** | Maximum complexity — the BERT router assigns a very high strong-win-rate score | `openrouter/google/gemini-3.1-pro-preview` |

Why COMPLEX is appropriate for tool use: smaller models (SIMPLE/MEDIUM tier targets) often fail to emit `tool_calls` reliably. The proxy detects tools-present in the request body and, if the BERT score already puts the request near the COMPLEX boundary, the threshold mapping naturally escalates.

---

## How the BERT router works

RouteLLM's `BERTRouter` is a fine-tuned BERT-based classifier trained on routing preference data. Given a user message, it estimates the probability that a strong model (GPT-4-class) would be preferred over a weak model — the `strong_win_rate` (a float 0–1).

Higher score = higher apparent request complexity:

| Score range | Tier |
|---|---|
| < 0.35 | SIMPLE |
| 0.35 – 0.60 | MEDIUM |
| 0.60 – 0.85 | COMPLEX |
| ≥ 0.85 | REASONING |

Thresholds are configurable in `~/proxy/litellm_config.yaml` under `routellm_thresholds`:

```yaml
routellm_thresholds:
  simple_medium: 0.35
  medium_complex: 0.60
  complex_reasoning: 0.85
```

Edit and restart the proxy to change them.

The BERT model is loaded from `routellm/bert_gpt4_augmented` (HuggingFace) at startup. Inference runs synchronously in a `ThreadPoolExecutor(max_workers=2)` with a 5-second timeout. On an i9-13900HK CPU this takes ~50-200ms per call.

---

## Tuning the thresholds

### When routing is too aggressive (too much COMPLEX/REASONING traffic)

Raise the thresholds. For example, to reduce REASONING traffic:

```yaml
routellm_thresholds:
  simple_medium: 0.35
  medium_complex: 0.60
  complex_reasoning: 0.90   # was 0.85
```

### When routing is too conservative (important tasks landing on SIMPLE)

Lower the thresholds:

```yaml
routellm_thresholds:
  simple_medium: 0.25   # was 0.35
  medium_complex: 0.50  # was 0.60
  complex_reasoning: 0.80
```

### Diagnosing a specific prompt

Check what score a prompt received:

```bash
journalctl --user -u nemoclaw-proxy.service -n 100 | grep "routellm score"
# [proxy] routellm score=0.731 -> COMPLEX
```

If the score is wrong for the prompt, the issue is in the model's training distribution, not the threshold config. In that case, swapping the checkpoint (see below) or falling back to manual routing for that use case is the right fix — threshold tuning can only shift the boundary, not fix a systematically mis-scored prompt type.

---

## Swapping the BERT checkpoint

The checkpoint is set in `litellm_config.yaml`:

```yaml
routellm_checkpoint: routellm/bert_gpt4_augmented
```

To use a different RouteLLM-compatible checkpoint:

1. Find a compatible checkpoint on HuggingFace (must implement `calculate_strong_win_rate`).
2. Edit `routellm_checkpoint` in `litellm_config.yaml`.
3. `systemctl --user restart nemoclaw-proxy.service`
4. The new checkpoint downloads automatically on startup.

Verify with:

```bash
journalctl --user -u nemoclaw-proxy.service --since "30 seconds ago" | grep "BERT router"
# [proxy] RouteLLM BERT router loaded: routellm/your-checkpoint
```

---

## The heartbeat short-circuit

Defined in `proxy.py`:

```python
if "HEARTBEAT.md" in last_user or "HEARTBEAT_OK" in last_user:
    # construct and return synthetic SSE response
```

This bypasses both the tier classifier and any cloud model call for OpenClaw's scheduled heartbeats. The proxy builds a streaming SSE response containing `HEARTBEAT_OK` and returns it directly — zero network, zero cost, zero latency.

To extend the pattern (e.g. for a different scheduled task):

```python
if any(s in last_user for s in (
    "HEARTBEAT.md", "HEARTBEAT_OK",
    "your_scheduled_check_string",
)):
    ...
```

Keep patterns narrow and unique — false positives return the synthetic reply and bypass real inference.

---

## Manual mode

Set `routing` to `manual` and the classifier doesn't run at all. Every request goes to `current-model`. Useful when:

- Debugging — pin a specific model to test
- Cost control — pin to a known-cheap model (e.g. `gemini-2.0-flash`)
- Outage avoidance — pin away from a model whose upstream is down
- Classifier fallback — if the BERT model fails to load, switching to manual is a reliable escape hatch

Manual mode also applies the per-model constraints from `models.json` (`max_output_tokens` cap, `is_reasoning` flag handling). Auto mode skips those because LiteLLM handles model-specific behavior at the OpenRouter level.

---

## When to choose auto vs manual

| Situation | Mode |
|---|---|
| Production / mixed traffic | **auto** — BERT router picks the cheapest viable model per request |
| Iterating on a single model | **manual** — pin the model, eliminate routing variance |
| Cost lockdown | **manual** with a cheap model (gemma-2.0-flash, claude-haiku) |
| Outage on a tier model | **manual** until the tier slug is swapped |
| Testing the thresholds | **auto** — that's the point |
| BERT model failed to load | **manual** — heuristic fallback is coarser than BERT |

Toggle anytime; both modes read state files on every request. No restart.
