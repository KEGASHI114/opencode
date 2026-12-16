# `packages/qj-ich` — Heritage Museum AI Harness

Independent domain package for the internal Qujiang District Intangible Cultural Heritage (ICH) Museum workbench built on top of `anomalyco/opencode` (MIT).

## Privacy Boundary (Two-Stage Delivery)

This directory is hosted in a **public** repository and contains **generic source code, configs, schemas, and synthetic tests only**.
Do **not** place any of the following here:

- Real server IPs, domains, or reverse-tunnel hostnames
- API keys, SSH private keys (`.pem`/`.key`), tokens, or credentials
- Real activity photos, sign-in sheets, or colleague account lists
- Internal Word templates, `.doc`/`.docx` heritage catalogs, SQLite databases, or internal writing samples

All private assets and real endpoint URLs are assembled offline outside this repository into a private data bundle (e.g. `qj-ich-private-bundle.tar.gz`) and installed alongside the clean base package under `/opt/qj-ich` and `/etc/qj-ich`.

## Layout (P1)

```text
packages/qj-ich/
├── README.md
├── AGENTS.md                         # Generic institutional workflow & safety rules
├── pyproject.toml                    # Python lint/test configuration
├── defaults/
│   ├── models-manifest.default.json  # Model-agnostic profile manifest (placeholder URL)
│   ├── policies.editor.json          # Managed policies for editor role
│   ├── policies.reviewer.json        # Managed policies for read-only reviewer role
│   └── policies.admin.json           # Managed policies for admin role
├── agents/
│   ├── activity-doc.md               # Activity record & plan specialist (uses ich/writer)
│   └── reviewer.md                   # Read-only auditor & proofreader (uses ich/writer)
├── skills/
│   └── activity-docs-generic/
│       └── SKILL.md                  # Generic workflow skeleton (private bundle supplies internal skill)
├── config/
│   └── compile_manifest.py           # Compiles models-manifest + role policies -> OpenCode v2 opencode.json
├── mcp/
│   └── docx-tools/
│       ├── requirements.txt          # python-docx, Pillow
│       ├── engine.py                 # Safe DOCX inspection, fill, audit, and PDF/PNG rendering
│       └── server.py                 # Zero-dependency stdio JSON-RPC 2.0 MCP server
└── tests/
    ├── test_docx_tools.py            # Synthetic template, EXIF, audit, and MCP stdio tests
    └── test_manifest.py              # Manifest compilation & policy compilation tests
```

## Running Tests

```bash
python3 -m pytest packages/qj-ich/tests -v
```
