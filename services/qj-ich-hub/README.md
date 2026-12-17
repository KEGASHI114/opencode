# `services/qj-ich-hub` — Local Central Control Hub

Lightweight, privacy-preserving FastAPI + SQLite WAL service for multi-user authentication, RBAC role policies, model manifest distribution, Basalt sub-key lifecycle bridging, and **metadata-only** audit logging.

> **Data Locality**: Binds strictly to `127.0.0.1:18095` by default. Never stores chat prompts, model responses, photos, or sign-in sheets. Any remote cloud proxy only forwards encrypted HTTPS traffic over an SSH reverse tunnel with zero persisted museum data.

## Runtime and upgrades

The Hub targets Python 3.8+ and retains Python 3.12 support. Use a resolver that selects
Python-compatible dependency releases from `requirements.txt`. For Python 3.8, use
FastAPI 0.115.x, Pydantic 2.10.x and Uvicorn 0.32.x with compatible cryptography,
argon2-cffi and PyJWT wheels. Prefer Python 3.12 for a new Hub.

Back up the database and gateway file before upgrading. Existing tokens lack the session
identifier and require a fresh login. The migration updates system-seeded role policies
and preserves administrator-edited policies. Review custom policies against the current
defaults and reinstall the system configuration on each machine. A password reset revokes
all sessions and removes the old gateway key. Use the key rotation action to issue a new one.
A failed gateway operation returns an error. Check the gateway and retry before treating
the change as complete. The Hub locks the gateway file through the database write and
restores the previous keys on exceptions. After an abrupt power loss, reconcile the gateway
file with user bindings before restarting service.

## Quick Start (Isolated Venv)

```bash
uv venv .venv
uv pip install --python .venv -r requirements.txt
QJ_HUB_DATA_DIR=./data .venv/bin/python run.py
```

On first launch without an admin account, a random one-time password is written to `initial_admin.txt` inside `QJ_HUB_DATA_DIR` (with `must_change_password=true`).

## Key Environment Variables

- `QJ_HUB_HOST` (default `127.0.0.1`) / `QJ_HUB_PORT` (default `18095`)
- `QJ_HUB_PREFIX` (default `/ich-hub`)
- `QJ_HUB_DATA_DIR` (default `./data`)
- `QJ_HUB_BASALT_PANEL_DIR` (optional path containing `keys.json` for sub-key auto-provisioning)
- `QJ_HUB_LLM_BASE_URL` (optional HTTPS `/llm/v1` endpoint written when seeding initial manifest)
- `QJ_HUB_MCP_DEFAULT_TEMPLATE` defaults to `/opt/qj-ich/templates/activity/default-template.docx` (override with your private bundle's installed template path). The Hub validates the full and system configurations but sends only the user configuration. Install the same template path in the client system configuration.
- `QJ_HUB_TRUST_PROXY_HEADERS` defaults to `0`. Uvicorn proxy parsing is disabled. With `1`, only a loopback peer may supply `X-Real-IP` or the last `X-Forwarded-For` entry. Configure the proxy to overwrite both headers. Login limits apply independently to IP, username and the combination.
- `QJ_HUB_DEFAULTS_DIR` / `QJ_HUB_COMPILE_MANIFEST` (auto-detected when run inside the repository)

## Running Tests

```bash
cd services/qj-ich-hub
python3 -m pytest tests -v
# Optional offline UI test with Playwright and Chromium already installed
python3 tests/browser_smoke.py
```
