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

## Layout

```text
packages/qj-ich/
├── README.md
├── AGENTS.md                         # Generic institutional workflow & safety rules
├── pyproject.toml                    # Python lint/test configuration
├── defaults/
│   ├── models-manifest.default.json  # Model-agnostic profile manifest (placeholder URL)
│   ├── policies.editor.json          # Managed policies for editor role
│   ├── policies.reviewer.json        # Managed policies for read-only reviewer role
│   ├── policies.readonly.json        # Managed policies for read-only archive viewer
│   └── policies.admin.json           # Managed policies for admin role
├── agents/
│   ├── activity-doc.md               # Activity record & plan specialist (ich/writer)
│   ├── publicity.md                  # WeChat/press/preview writer (ich/writer, read-only)
│   ├── archive.md                    # ICH catalog & archive Q&A (ich/fast, read-only)
│   └── reviewer.md                   # Read-only auditor & proofreader (ich/writer)
├── skills/
│   ├── activity-docs-generic/        # Generic activity workflow skeleton
│   ├── qujiang-publicity/            # Publicity copywriting workflow & privacy checklist
│   ├── qujiang-archive-query/        # Catalog search & citation discipline
│   └── qujiang-doc-review/           # Read-only proofreading checklist
├── config/
│   └── compile_manifest.py           # Compiles models-manifest + role policies -> OpenCode v2 opencode.json
├── knowledge/
│   ├── tokenizer.py                  # Stdlib CJK bigram/unigram + ASCII FTS5 tokenizer
│   └── scripts/ingest_catalog.py     # Offline .doc/.docx/.txt/.md -> read-only FTS5 catalog.db builder
├── mcp/
│   ├── docx-tools/                   # Safe DOCX inspection, fill, audit, PDF/PNG rendering + stdio server
│   ├── archive-search/               # Read-only FTS5 catalog search engine + stdio server (stdlib)
│   └── web-search/                   # PII-guarded, SSRF-protected craft background search + stdio server (stdlib)
├── evals/
│   ├── README.md                     # Deterministic grader & live model comparison instructions
│   ├── graders/activity_docx.py      # Audit + anti-hallucination grader
│   ├── cases/                        # 100% synthetic JSON benchmark cases
│   └── run_eval.py                   # Offline (--mode grader) and live (--mode live) runner
├── client/
│   ├── audit_queue.py                # Offline SQLite WAL metadata-only audit queue & uploader (stdlib)
│   └── hub_sync.py                   # Client CLI for Hub login, password change, ETag sync & tests (stdlib)
└── tests/
    ├── test_docx_tools.py            # Synthetic template, EXIF, audit, and MCP stdio tests
    ├── test_manifest.py              # Manifest compilation, role policies & MCP CLI tests
    ├── test_archive_search.py        # Tokenizer, ingester PII redaction, FTS5 read-only & MCP tests
    ├── test_web_search.py            # PII guard, SSRF guard, authority ranking & MCP tests
    ├── test_client_sync.py           # Offline audit queue & Hub sync CLI tests
    └── test_evals.py                 # Grader suite & hallucination detection tests
```

## Running Tests & Evals

```bash
python3 -m pytest packages/qj-ich/tests -v
python3 packages/qj-ich/evals/run_eval.py --mode grader
```
