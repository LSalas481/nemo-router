# NemoClaw Model Router Proxy

A local FastAPI proxy that sits between a NemoClaw sandbox and OpenRouter. It uses RouteLLM's BERT router (in-process, no GPU needed) to classify each request and route it to the right tier model (cheap fast → expensive smart), without re-onboarding the sandbox.

```
NemoClaw sandbox  →  proxy:4141  →  RouteLLM BERT (in-process)  →  tier target on OpenRouter
                       ↑                                                      ↓
                  proxy-token auth                                      streaming response
```

## What it does

- **Strips the model field** baked in at NemoClaw onboarding (#733 workaround) — the sandbox can't pin you to one model
- **Classifies every request** as SIMPLE / MEDIUM / COMPLEX / REASONING via RouteLLM's BERT router (runs in a thread pool; no Ollama required)
- **Dispatches to a tier-specific OpenRouter model** based on the classification
- **Short-circuits scheduled heartbeats** with a synthetic local response so periodic agent pings never hit a cloud model
- **Bridges Google APIs** at `/googleapis/` and `/gauth/` routes — the sandbox can't reach HTTPS directly, the proxy can
- **Authenticates with an internal token** so only the sandbox can use the proxy
- **Streams responses back as SSE** in OpenAI-compatible format

## Documentation index

| File | What's in it |
|---|---|
| [`SETUP_GUIDE.md`](SETUP_GUIDE.md) | Full end-to-end setup from a fresh WSL2 install |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | How the pieces fit together, request lifecycle, file layout |
| [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) | Every config file, every knob, what it does |
| [`docs/ROUTING.md`](docs/ROUTING.md) | Classifier prompt, tier definitions, tuning guidance |
| [`docs/POLICIES.md`](docs/POLICIES.md) | NemoClaw network policies, web access, custom presets |
| [`docs/OPERATIONS.md`](docs/OPERATIONS.md) | Daily ops: logs, restart, swap models, switch routing modes |
| [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) | Common errors and fixes |
| [`docs/GOOGLE_CALENDAR.md`](docs/GOOGLE_CALENDAR.md) | Google Calendar integration via service account + host bridge |
| [`docs/API.md`](docs/API.md) | Proxy HTTP endpoint reference |

## Quick reference

```bash
# Start / stop / restart
systemctl --user start    nemoclaw-proxy.service
systemctl --user restart  nemoclaw-proxy.service
systemctl --user stop     nemoclaw-proxy.service

# Live logs (tier decisions, errors, completions)
journalctl --user -u nemoclaw-proxy.service -f

# Health check
curl -s http://localhost:4141/health

# Toggle auto vs manual routing
curl -s -X POST http://localhost:4141/routing \
  -H "Authorization: Bearer $(cat ~/.nemoclaw/proxy-token)" \
  -H "Content-Type: application/json" \
  -d '{"auto": true}'

# Switch model (manual mode only)
echo "openrouter/anthropic/claude-sonnet-4.6" > ~/.nemoclaw/current-model
```

## File layout

```
~/proxy/                              # this repo
├── proxy.py                          # FastAPI + classifier logic
├── store_key.py                      # one-shot OpenRouter key writer
├── litellm_config.yaml               # tier-to-model mapping
├── web-browsing.yaml                 # custom NemoClaw network policy
├── pyproject.toml + uv.lock          # uv-managed deps
├── README.md                         # this file
├── SETUP_GUIDE.md                    # step-by-step
└── docs/                             # topic docs

~/.nemoclaw/                          # runtime state
├── proxy-token                       # 0600 internal auth (auto-generated)
├── openrouter-key                    # 0600 OpenRouter API key
├── current-model                     # active model in manual mode
├── routing                           # "auto" or "manual"
└── models.json                       # manual-mode model catalog

~/.config/systemd/user/
└── nemoclaw-proxy.service            # the only service unit
```

## License / attribution

Internal tool. Built on top of LiteLLM, FastAPI, RouteLLM, and NVIDIA NemoClaw.
