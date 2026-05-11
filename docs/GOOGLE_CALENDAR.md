# Google Calendar Integration

How the agent accesses Google Calendar via the host-side bridge.

---

## Why a bridge?

The sandbox outbound proxy (`10.200.0.1:3128`) is HTTP-only — it cannot establish HTTPS tunnels (no CONNECT support). Google Calendar API requires HTTPS. The bridge is a FastAPI service on the host that accepts HTTP from the sandbox and forwards to Google APIs over HTTPS.

---

## Architecture

```
Sandbox (agent)
    │  HTTP GET /googleapis/calendar/v3/...
    ▼
host.openshell.internal:4143  (google_bridge.py)
    │  HTTPS GET https://www.googleapis.com/calendar/v3/...
    ▼
Google APIs
```

Token exchange follows the same path via `/gauth/token` → `https://oauth2.googleapis.com/token`.

---

## Bridge endpoints (from inside sandbox)

| Route | Upstream |
|---|---|
| `http://host.openshell.internal:4143/googleapis/{path}` | `https://www.googleapis.com/{path}` |
| `http://host.openshell.internal:4143/gauth/{path}` | `https://oauth2.googleapis.com/{path}` |

The bridge requires no authentication — it's only reachable from inside the sandbox via the `google-bridge` policy.

---

## Service account

Authentication uses a Google Cloud service account (no user OAuth flow needed).

| Detail | Value |
|---|---|
| Service account email | `<your-agent>@<your-gcp-project>.iam.gserviceaccount.com` |
| Project | `<your-gcp-project>` |
| Key file (in sandbox) | `/sandbox/.openclaw/workspace/google-service-account.json` |
| Calendar name | Your calendar name |
| Calendar ID | `<calendar-id>@group.calendar.google.com` — find in Google Calendar settings |
| Calendar shared with | `<your-agent>@<your-gcp-project>.iam.gserviceaccount.com` — Make changes to events |

---

## What to tell the agent

> Your Google Calendar service account key is at `/sandbox/.openclaw/workspace/google-service-account.json`.
>
> Use these bridge endpoints:
> - Token exchange: `http://host.openshell.internal:4143/gauth/token`
> - Calendar events: `http://host.openshell.internal:4143/googleapis/calendar/v3/calendars/<calendar-id>%40group.calendar.google.com/events`
>
> Replace `<calendar-id>` with the ID from Google Calendar → Settings → your calendar → Calendar ID.

---

## Required sandbox policies

Three policies must be active for calendar access to work:

```bash
nemoclaw <sandbox> policy-list | grep -E "google-bridge|google-api|local-inference"
# all three should show ●
```

To re-apply after a rebuild:

```bash
nemoclaw <sandbox> policy-add local-inference --yes
nemoclaw <sandbox> policy-add --from-file ~/proxy/google-api.yaml --yes
nemoclaw <sandbox> policy-add --from-file ~/proxy/google-bridge-policy.yaml --yes
```

---

## Service management

```bash
# status
systemctl --user status nemoclaw-google-bridge.service

# restart
systemctl --user restart nemoclaw-google-bridge.service

# logs
journalctl --user -u nemoclaw-google-bridge.service -f

# health check
curl -s http://localhost:4143/health
```

---

## Testing from the host

```bash
cd ~/proxy && uv run python3 << 'EOF'
import datetime, requests, google.auth.transport.requests
from google.oauth2 import service_account

SA_FILE = "/tmp/test-sa.json"   # copy key here temporarily
CAL_ID = "<your-calendar-id>@group.calendar.google.com"

creds = service_account.Credentials.from_service_account_file(
    SA_FILE, scopes=["https://www.googleapis.com/auth/calendar"]
)
session = requests.Session()
creds.refresh(google.auth.transport.requests.Request(session))

tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
resp = session.post(
    f"https://www.googleapis.com/calendar/v3/calendars/{CAL_ID}/events",
    headers={"Authorization": f"Bearer {creds.token}"},
    json={
        "summary": "test",
        "start": {"dateTime": f"{tomorrow}T08:00:00", "timeZone": "America/Chicago"},
        "end":   {"dateTime": f"{tomorrow}T09:00:00", "timeZone": "America/Chicago"},
    },
)
print(resp.status_code, resp.json().get("id"))
EOF
```

A `200` response with an event ID confirms end-to-end access.
