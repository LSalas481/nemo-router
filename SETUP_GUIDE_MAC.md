# Setup Guide — NemoClaw Model Router Proxy (macOS)

End-to-end setup for macOS using the automated setup script.

**Time required:** ~5 minutes (most time is waiting for dependencies to install).

---

## Quick Start

```bash
# Clone the repo (if you haven't already)
git clone <repo-url>
cd nemo-router

# Run the setup script
./setup-mac.sh
```

The script will:
- ✓ Check Python 3.12+ and NemoClaw CLI prerequisites
- ✓ Install Python dependencies with `uv sync`
- ✓ Prompt for your OpenRouter API key and save it securely
- ✓ Create runtime state files (`~/.nemoclaw/`)
- ✓ Auto-detect proxy location and generate the launchd plist with correct paths
- ✓ Load the launchd service and verify it's running
- ✓ Print next steps

---

## What the script does

The `setup-mac.sh` automation handles all of these:

1. **Prerequisites check** — validates Python 3.12+, `uv`, and `nemoclaw` CLI
2. **Dependency install** — runs `uv sync` to lock and install all Python packages
3. **Config directory** — creates `~/.nemoclaw/` with proper permissions
4. **OpenRouter API key** — prompts you securely and stores at `~/.nemoclaw/openrouter-key`
5. **Runtime state** — initializes `current-model`, `routing`, and `models.json` files
6. **Path detection** — discovers the proxy location automatically using `$(dirname "${BASH_SOURCE[0]}")`
7. **Plist generation** — creates `~/Library/LaunchAgents/com.nemoclaw.proxy.plist` with correct absolute paths
8. **Service load** — registers the service with launchd and starts it
9. **Verification** — tests `http://localhost:4141/health` to confirm it's running

**No manual path editing required** — the script works from any location.

---

## Manual Setup (Optional)

If you prefer to set up manually instead of using the script, follow these steps:

### 0. Prerequisites

```bash
# macOS 12+
sw_vers

# Python 3.12+
python3 --version

# uv package manager — install if missing
which uv || curl -LsSf https://astral.sh/uv/install.sh | sh

# NemoClaw CLI installed
which nemoclaw
```

**Ollama is not required.** The request classifier is RouteLLM's BERT router (a PyTorch model that runs in-process). Ollama is only needed if you configure an Ollama model as one of the tier targets in `litellm_config.yaml`; the default config uses OpenRouter for all tiers.

### 1. Clone and install dependencies

```bash
git clone <repo-url> /path/to/proxy
cd /path/to/proxy
uv sync
```

### 2. Create config directory and store API key

```bash
mkdir -p ~/.nemoclaw && chmod 700 ~/.nemoclaw
uv run python store_key.py
# Paste your OpenRouter API key (starts with sk-or-v1-...)
```

Get your key from https://openrouter.ai/keys.

### 3. Initialize runtime state files

```bash
echo "openrouter/anthropic/claude-sonnet-4.6" > ~/.nemoclaw/current-model
echo "manual" > ~/.nemoclaw/routing
chmod 0600 ~/.nemoclaw/current-model ~/.nemoclaw/routing
```

Create `~/.nemoclaw/models.json`:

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

### 4. Create and load the launchd service

Find the exact path to your proxy directory:

```bash
PROXY_PATH="/path/to/proxy"  # Replace with actual path
UV_BIN="$HOME/.local/bin/uv"
```

Create `~/Library/LaunchAgents/com.nemoclaw.proxy.plist`:

```bash
mkdir -p ~/Library/LaunchAgents
```

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.nemoclaw.proxy</string>
    <key>ProgramArguments</key>
    <array>
        <string>$UV_BIN</string>
        <string>run</string>
        <string>--directory</string>
        <string>$PROXY_PATH</string>
        <string>uvicorn</string>
        <string>proxy:app</string>
        <string>--host</string>
        <string>0.0.0.0</string>
        <string>--port</string>
        <string>4141</string>
    </array>
    <key>WorkingDirectory</key>
    <string>$PROXY_PATH</string>
    <key>StandardOutPath</key>
    <string>/tmp/nemoclaw-proxy.log</string>
    <key>StandardErrorPath</key>
    <string>/tmp/nemoclaw-proxy-error.log</string>
    <key>KeepAlive</key>
    <true/>
    <key>RunAtLoad</key>
    <true/>
</dict>
</plist>
```

Replace `$UV_BIN` and `$PROXY_PATH` with the actual values from above.

Load the service:

```bash
launchctl load ~/Library/LaunchAgents/com.nemoclaw.proxy.plist
```

---

## Verify the proxy is running

```bash
curl -s http://localhost:4141/health
# Expected: {"status":"ok","routing":"manual","model":"openrouter/anthropic/claude-sonnet-4.6"}
```

Check service status:

```bash
launchctl list | grep nemoclaw.proxy
```

View logs:

```bash
tail -f /tmp/nemoclaw-proxy.log
```

Optional smoke test:

```bash
TOKEN=$(cat ~/.nemoclaw/proxy-token)
curl -s -X POST http://localhost:4141/v1/chat/completions \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"hi"}],"stream":false}' \
  --max-time 30 | head -c 500
```

---

## Onboard the NemoClaw sandbox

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
| Sandbox name | choose any short name (e.g. `agent`) |
| Provider type | **Other OpenAI-compatible endpoint** (option 3) |
| Base URL | `http://host.docker.internal:4141` |
| API key | (already provided via `COMPATIBLE_API_KEY`) |
| Model ID | anything (proxy strips it) |

---

## (Optional) Switch to auto-routing

```bash
curl -s -X POST http://localhost:4141/routing \
  -H "Authorization: Bearer $(cat ~/.nemoclaw/proxy-token)" \
  -H "Content-Type: application/json" \
  -d '{"auto": true}'
```

See [`docs/ROUTING.md`](docs/ROUTING.md) for tuning the classifier.

---

## (Optional) Enable web browsing

```bash
# Web search only
nemoclaw <sandbox> policy-add brave

# Custom allowlist for general browsing
nemoclaw <sandbox> policy-add --from-file ./web-browsing.yaml --yes
```

See [`docs/POLICIES.md`](docs/POLICIES.md) for details.

---

## Troubleshooting

**Service won't start:**
```bash
launchctl unload ~/Library/LaunchAgents/com.nemoclaw.proxy.plist
launchctl load ~/Library/LaunchAgents/com.nemoclaw.proxy.plist
```

**Check service logs:**
```bash
tail -f /tmp/nemoclaw-proxy.log
tail -f /tmp/nemoclaw-proxy-error.log
```

**Manually run the proxy to debug:**
```bash
cd /path/to/proxy
uv run uvicorn proxy:app --host 0.0.0.0 --port 4141
```

**Port 4141 already in use:**
```bash
lsof -i :4141
```

**Manage the service:**
```bash
launchctl list com.nemoclaw.proxy               # status
launchctl stop com.nemoclaw.proxy                # stop
launchctl start com.nemoclaw.proxy               # start
launchctl unload ~/Library/LaunchAgents/com.nemoclaw.proxy.plist  # disable
```

---

## Next steps

- Tune the classifier system prompt → [`docs/ROUTING.md`](docs/ROUTING.md)
- Swap tier models → [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md)
- Add web-fetch domains → [`docs/POLICIES.md`](docs/POLICIES.md)
- Understand the request lifecycle → [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- Debug a 429 or timeout → [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md)
