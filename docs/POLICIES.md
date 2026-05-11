# Network Policies

> `<sandbox>` throughout this file is the name you gave the NemoClaw sandbox at onboarding time. Substitute your actual name (run `nemoclaw list` to see it).

NemoClaw sandboxes are deny-by-default for outbound network. Each external service the agent reaches needs an explicit policy. This doc covers built-in presets, custom presets (the `web-browsing` allowlist), and the schema.

---

## Why policies matter

The agent has tools (`web_search`, `web_fetch`, `browser`, etc.) wired into its system prompt. Those tools, when called, attempt outbound HTTP. Without a matching policy, the call hits the sandbox's network firewall and is blocked silently — no error to the user, just a "search returned nothing" feel.

Symptom this catches: "web search isn't working" — but the model is correctly emitting `tool_calls`; the sandbox just refuses the egress.

---

## Listing current policies

```bash
nemoclaw <sandbox> policy-list
```

Output uses ● = applied, ○ = not applied:

```
Policy presets for sandbox '<sandbox>':
  ● brave        — Brave Search API access
  ○ brew         — Homebrew package manager access
  ● discord      — Discord API, gateway, and CDN access
  ○ github       — GitHub.com and GitHub API access
  ● huggingface  — Hugging Face Hub
  ○ jira         — Jira and Atlassian Cloud access
  ○ local-inference — Local inference (Ollama, vLLM) via host gateway
  ● npm          — npm and Yarn registry access
  ○ outlook      — Microsoft Outlook and Graph API access
  ● pypi         — PyPI access
  ○ slack        — Slack API
  ● telegram     — Telegram Bot API
  ● web-browsing — custom preset
```

A "recorded locally, not active on gateway" annotation usually means the local CLI cache lags the gateway state. The gateway's policy is authoritative.

---

## Adding a built-in preset

Interactive picker:

```bash
nemoclaw <sandbox> policy-add
```

Or by name with auto-confirm:

```bash
nemoclaw <sandbox> policy-add brave --yes
nemoclaw <sandbox> policy-add github --yes
```

**Built-in presets and what they enable:**

| Preset | Domains | Use case |
|---|---|---|
| `brave` | api.search.brave.com | The agent's `web_search` tool |
| `github` | github.com, api.github.com | git/gh commands inside sandbox |
| `huggingface` | huggingface.co, cdn-lfs, router | from_pretrained / inference API |
| `npm` | npm registry | `npm install` inside sandbox |
| `pypi` | pypi.org | `pip install` |
| `brew` | Linuxbrew | `brew install` |
| `telegram` | api.telegram.org | Bot messaging |
| `slack` | api.slack.com | Slack integration |
| `discord` | discord.com, gateway, CDN | Discord integration |
| `jira` | *.atlassian.net | Jira API |
| `outlook` | outlook + Graph API | Microsoft Outlook |
| `local-inference` | host gateway | Reach local Ollama/vLLM via the host |

---

## Removing a preset

```bash
nemoclaw <sandbox> policy-remove <name> --yes
```

---

## Custom presets in this repo

| File | Preset name | What it opens |
|---|---|---|
| `~/proxy/web-browsing.yaml` | `web-browsing` | ~110 curated domains for general browsing |
| `~/proxy/google-api.yaml` | `google-api` | `accounts.google.com`, `oauth2.googleapis.com`, `*.googleapis.com` |
| `~/proxy/google-bridge-policy.yaml` | `google-bridge` | `host.openshell.internal:4143` (SSRF bypass for the local Google bridge) |

Apply any of them with:

```bash
nemoclaw <sandbox> policy-add --from-file ~/proxy/<file>.yaml --yes
```

> **After a sandbox rebuild**, all custom policies are wiped and must be re-applied. Built-in presets (brave, github, etc.) also need re-applying if they were active. Run `nemoclaw <sandbox> policy-list` after a rebuild to see what's missing.

---

## Custom preset: the `web-browsing` allowlist

Built-in presets are per-service. For general web browsing (so `web_fetch` and `browser` can reach arbitrary pages), you need a custom preset.

The repo includes `~/proxy/web-browsing.yaml` with a curated allowlist of common useful domains. To apply:

```bash
nemoclaw <sandbox> policy-add --from-file ~/proxy/web-browsing.yaml --yes
```

The validator will reject:

- Bare wildcards: `host: "*"` — explicitly forbidden by NemoClaw policy validator
- TLD wildcards: `host: "*.com"` — forbidden for the same reason

What works:

- Single domain: `host: "wikipedia.org"`
- Subdomain wildcard: `host: "*.wikipedia.org"` ✅

This is intentional — prevents an agent from reaching any random `.com` (typosquatting risk).

### What the bundled allowlist covers

`~/proxy/web-browsing.yaml` includes ~110 domains across categories:

- **Reference & Q&A** — Wikipedia, Wikimedia, Stack Overflow/Exchange, Reddit
- **Documentation hubs** — readthedocs, MDN, python.org, rust-lang.org, golang.org, kubernetes.io, docker.com
- **News** — BBC, Reuters, AP, NYT, Guardian, Ars Technica, The Verge, TechCrunch, HN
- **Code/tooling** — crates.io, rubygems, gitlab, bitbucket
- **Cloud docs** — AWS, Azure, Microsoft, GCP
- **Search/AI** — DuckDuckGo, Bing
- **CDN backbones** — Cloudflare, CloudFront, Fastly, Akamai, jsDelivr, unpkg
- **Cars** — listings (cars.com, autotrader, cargurus, carmax, etc.), reviews (caranddriver, motortrend, Consumer Reports), OEMs (Toyota, Honda, Ford, Tesla, BMW, etc.)

### Extending the allowlist

Edit `~/proxy/web-browsing.yaml`. Add entries to `network_policies.web-browsing.endpoints`:

```yaml
endpoints:
  - { host: "*.example.com",   port: 443, access: full }
  - { host: "specific-site.org", port: 443, access: full }
```

Re-apply (this overwrites, not appends):

```bash
nemoclaw <sandbox> policy-add --from-file ~/proxy/web-browsing.yaml --yes
```

You'll see `Policy version N submitted` and `Policy version N loaded` in the output.

---

## Policy preset schema

Reference: `~/.nemoclaw/source/schemas/policy-preset.schema.json`. Minimal valid file:

```yaml
preset:
  name: my-preset
  description: "What this preset does"

network_policies:
  my-preset:
    name: my-preset
    endpoints:
      - host: example.com           # exact domain
        port: 443
        access: full                # any HTTP method, any path
      - host: "*.example.com"       # subdomain wildcard
        port: 443
        access: full
    binaries:                       # optional — restricts which binaries can use this network
      - { path: "/**" }             # any binary
      - { path: "/usr/bin/curl" }   # specific binary
```

Two access models for an endpoint:

**`access: full`** — allows any HTTP method and path. Simplest.

**`protocol: rest` + `rules`** — fine-grained:

### SSRF bypass for internal host addresses

When a policy targets `host.openshell.internal` (or any private IP), the sandbox proxy's SSRF guard blocks the connection unless the policy explicitly allowlists the resolved IP range. Use `allowed_ips` alongside `protocol: rest`:

```yaml
endpoints:
  - host: host.openshell.internal
    port: 4143
    protocol: rest
    enforcement: enforce
    allowed_ips:
      - 10.0.0.0/8
      - 172.16.0.0/12
      - 192.168.0.0/16
    rules:
      - allow: { method: GET,    path: "/**" }
      - allow: { method: POST,   path: "/**" }
```

Without `allowed_ips`, requests to internal addresses return `{"error":"ssrf_denied"}` even with the policy applied. See `~/proxy/google-bridge-policy.yaml` for the working example.

```yaml
- host: api.example.com
  port: 443
  protocol: rest
  enforcement: enforce
  rules:
    - allow: { method: GET, path: "/**" }
    - allow: { method: POST, path: "/api/v1/specific" }
```

Methods: GET, POST, PUT, PATCH, DELETE, HEAD, OPTIONS. Paths: must start with `/`, support `**` glob.

`enforcement: enforce` denies non-matching; `enforcement: audit` logs but allows.

`tls`: `terminate` (default — proxy sees plaintext), `passthrough`, or `skip` (CONNECT tunnel — needed for WebSockets like `gateway.discord.gg`).

---

## Common gotchas

**"`* matches all hosts; use specific patterns like '*.example.com'`"** — your YAML has a too-wide wildcard. Anchor to a real domain.

**"Policy version N failed to load"** — the gateway rejected the policy. Read the error message; it's specific. Common causes: bad host pattern, missing required field (`port`), or referencing a path that doesn't start with `/`.

**Agent says "I searched but found nothing"** — likely the policy isn't applied OR the model isn't actually emitting `tool_calls`. Check:

```bash
# Is the relevant preset active?
nemoclaw <sandbox> policy-list

# Is the request reaching a tool-capable tier model?
journalctl --user -u nemoclaw-proxy.service -n 50 | grep "routellm score"
```

If the request landed on SIMPLE (gemma) but should have hit COMPLEX (minimax), tune the classifier. See [`ROUTING.md`](ROUTING.md).

---

## Security tradeoff for `web-browsing`

A broad allowlist increases the agent's attack surface — a compromised agent could exfiltrate to any allowlisted host. The model used:

- The sandbox itself is a real container boundary (process isolation, no host access)
- The proxy auth-gates the LLM key, so the agent can't run up arbitrary OpenRouter charges
- The allowlist is curated, not wildcarded — known typosquat targets are excluded

Adjust the allowlist scope based on your trust posture. For high-stakes use cases, narrow to a 10-domain allowlist instead of 110.
