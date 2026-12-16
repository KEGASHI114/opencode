# `services/qj-ich-hub` — Local Central Control Hub

Lightweight, privacy-preserving FastAPI + SQLite WAL service for multi-user authentication, RBAC role policies, model manifest distribution, Basalt sub-key lifecycle bridging, and **metadata-only** audit logging.

> **Data Locality**: Binds strictly to `127.0.0.1:18095` by default. Never stores chat prompts, model responses, photos, or sign-in sheets. Any remote cloud proxy only forwards encrypted HTTPS traffic over an SSH reverse tunnel with zero persisted museum data.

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
- `QJ_HUB_MCP_DEFAULT_TEMPLATE` (optional template path embedded in compiled client `opencode_config`)
- `QJ_HUB_DEFAULTS_DIR` / `QJ_HUB_COMPILE_MANIFEST` (auto-detected when run inside the repository)

## Running Tests

```bash
python3 -m pytest services/qj-ich-hub/tests -v
```
