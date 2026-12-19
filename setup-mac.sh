#!/bin/bash
set -e

# NemoClaw Proxy Setup for macOS
# Auto-detects proxy location and configures launchd service

PROXY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USERNAME="$(whoami)"
UV_BIN="$(which uv)"
NEMOCLAW_DIR="$HOME/.nemoclaw"
LAUNCHD_PLIST="$HOME/Library/LaunchAgents/com.nemoclaw.proxy.plist"

echo "🚀 NemoClaw Proxy Setup for macOS"
echo "=================================="
echo "Proxy directory: $PROXY_DIR"
echo "Username: $USERNAME"
echo ""

# Step 1: Check prerequisites
echo "📋 Checking prerequisites..."

if ! command -v python3 &> /dev/null; then
    echo "❌ Python 3 not found. Please install Python 3.12+"
    exit 1
fi

PYTHON_VERSION=$(python3 --version 2>&1 | awk '{print $2}' | cut -d. -f1,2)
if [[ $(echo "$PYTHON_VERSION < 3.12" | bc) -eq 1 ]]; then
    echo "❌ Python 3.12+ required, found $PYTHON_VERSION"
    exit 1
fi
echo "✓ Python $PYTHON_VERSION"

if ! command -v uv &> /dev/null; then
    echo "📦 Installing uv..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi
echo "✓ uv installed"

if ! command -v nemoclaw &> /dev/null; then
    echo "❌ NemoClaw CLI not found. Please install nemoclaw first."
    exit 1
fi
echo "✓ NemoClaw CLI found"

echo ""

# Step 2: Install Python dependencies
echo "📦 Installing Python dependencies..."
cd "$PROXY_DIR"
uv sync
echo "✓ Dependencies installed"

echo ""

# Step 3: Create nemoclaw directory
echo "📂 Setting up ~/.nemoclaw directory..."
mkdir -p "$NEMOCLAW_DIR"
chmod 700 "$NEMOCLAW_DIR"
echo "✓ Created $NEMOCLAW_DIR"

echo ""

# Step 4: Store OpenRouter API key
echo "🔑 Storing OpenRouter API key..."
echo "If you don't have one yet, get it from https://openrouter.ai/keys"
echo ""
uv run python store_key.py
echo "✓ API key stored at $NEMOCLAW_DIR/openrouter-key"

echo ""

# Step 5: Initialize runtime state files
echo "🎯 Initializing runtime state files..."
echo "openrouter/anthropic/claude-sonnet-4.6" > "$NEMOCLAW_DIR/current-model"
echo "manual" > "$NEMOCLAW_DIR/routing"
chmod 0600 "$NEMOCLAW_DIR/current-model" "$NEMOCLAW_DIR/routing"

cat > "$NEMOCLAW_DIR/models.json" << 'EOF'
{
  "openrouter/anthropic/claude-sonnet-4.6": {
    "owned_by": "anthropic",
    "context_window": 200000,
    "max_output_tokens": 8192,
    "is_reasoning": false
  }
}
EOF
echo "✓ Created runtime state files"

echo ""

# Step 6: Create launchd plist
echo "⚙️  Creating launchd service..."
mkdir -p "$HOME/Library/LaunchAgents"

cat > "$LAUNCHD_PLIST" << EOF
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
        <string>$PROXY_DIR</string>
        <string>uvicorn</string>
        <string>proxy:app</string>
        <string>--host</string>
        <string>0.0.0.0</string>
        <string>--port</string>
        <string>4141</string>
    </array>
    <key>WorkingDirectory</key>
    <string>$PROXY_DIR</string>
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
EOF

chmod 644 "$LAUNCHD_PLIST"
echo "✓ Created launchd plist at $LAUNCHD_PLIST"

echo ""

# Step 7: Load the service
echo "🚀 Loading launchd service..."
launchctl unload "$LAUNCHD_PLIST" 2>/dev/null || true
launchctl load "$LAUNCHD_PLIST"

# Give it a moment to start
sleep 2

echo "✓ Service loaded"

echo ""

# Step 8: Verify the service is running
echo "✅ Verifying proxy health..."
if curl -s http://localhost:4141/health > /dev/null 2>&1; then
    HEALTH=$(curl -s http://localhost:4141/health)
    echo "✓ Proxy is healthy: $HEALTH"
else
    echo "⚠️  Proxy not responding yet. Check logs:"
    echo "   tail -f /tmp/nemoclaw-proxy.log"
    sleep 3
fi

echo ""

# Step 9: Show next steps
echo "=================================="
echo "✨ Setup complete!"
echo ""
echo "Next steps:"
echo ""
echo "1. Onboard your NemoClaw sandbox:"
echo "   COMPATIBLE_API_KEY=\$(cat ~/.nemoclaw/proxy-token) \\"
echo "   NEMOCLAW_CONTEXT_WINDOW=1000000 \\"
echo "   NEMOCLAW_MAX_TOKENS=32000 \\"
echo "   NEMOCLAW_AGENT_TIMEOUT=600 \\"
echo "   nemoclaw onboard"
echo ""
echo "   When prompted for Base URL, use: http://host.docker.internal:4141"
echo ""
echo "2. Check service status:"
echo "   launchctl list | grep nemoclaw.proxy"
echo ""
echo "3. View logs:"
echo "   tail -f /tmp/nemoclaw-proxy.log"
echo ""
echo "4. Manage service:"
echo "   launchctl unload ~/Library/LaunchAgents/com.nemoclaw.proxy.plist   # stop"
echo "   launchctl load ~/Library/LaunchAgents/com.nemoclaw.proxy.plist     # start"
echo ""
