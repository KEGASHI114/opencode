# Upstream Diff Ledger

Base repository: `anomalyco/opencode` (MIT License, baseline commit `55249ec4`, version `2.5.1`).
All edits to existing upstream files are tagged with `// [QJ-ICH]` or `# [QJ-ICH]` to simplify rebasing/merging future upstream releases.

## Privacy Boundary

This public repository contains **source code and generic build/harness templates only**.
No internal server IP/domain, API keys, SSH private keys, model weights, photos, sign-in sheets, `.doc`/`.docx` templates, heritage catalogs, or writing samples may be committed here. Private configuration and assets are bundled offline outside this repository.

## Modified Upstream Files

| File | Phase | Reason |
| --- | --- | --- |
| `.gitignore` | P0 | Ignore local private bundles (`ich-private/`), keys/certs, SQLite DBs, `.basalt` models, and Office documents. |
| `packages/desktop/apps/desktop/scripts/package-linux.sh` | P0 | Add opt-in `OPENCODE_RUNE_ADD_CPU_DESKTOP=1` flag to include a `RUNE_CPU_FIRST=only` desktop entry in the `.deb` for systems needing CPU rendering fallback. |
| `packages/server/src/options.ts` | P1 | Expose optional `config.system` string on `AppOptions` to select an isolated managed system config directory (e.g. `/etc/qj-ich`). |
| `packages/server/src/routes.ts` | P1 | Forward `options.config?.system` into `Config.configured(...)`. |
| `packages/cli/src/server-process.ts` | P1 | Default `models.fetch` off unless explicitly enabled (`OPENCODE_ENABLE_MODELS_FETCH=1` or `OPENCODE_DISABLE_MODELS_FETCH=0`), and forward `OPENCODE_DISABLE_MODELS_SNAPSHOT` and `OPENCODE_SYSTEM_CONFIG_DIR`. |

## Added Files (Fork-Only)

| Path | Phase | Purpose |
| --- | --- | --- |
| `UPSTREAM_DIFF.md` | P0 | Track all changes relative to `anomalyco/opencode`. |
| `.github/workflows/build-kylin-arm64.yml` | P0 | Build and verify `linux-arm64` CLI + Rune desktop `.deb` and `.AppImage` (`glibc <= 2.31`) on `ubuntu-24.04-arm`, gated by a tracked-file privacy/secret check. |
| `.github/workflows/check-qj-ich.yml` | P1 | Fast PR/push check on `qj-ich/main`: privacy guard, `packages/qj-ich` Python tests, Bun typecheck for modified `server`/`cli` packages, and OpenCode v2 schema validation of compiled manifests & agent frontmatter. |
| `packages/qj-ich/` | P1 | Independent domain harness (generic `AGENTS.md`, `models-manifest.default.json`, role policies, `activity-doc` & `reviewer` agents, generic skill skeleton, `compile_manifest.py`, `mcp/docx-tools` stdio server & engine, and synthetic unit tests). Zero private assets. |
| `packages/qj-ich/` (P2 extensions) | P2 | Added `publicity` & `archive` agents, `policies.readonly.json`, 3 public skills (`qujiang-publicity`, `qujiang-archive-query`, `qujiang-doc-review`), stdlib CJK `knowledge/` tokenizer & offline `ingest_catalog.py`, `mcp/archive-search` (read-only FTS5), `mcp/web-search` (PII/SSRF-guarded), `compile_manifest.py` MCP helpers, synthetic `evals/` suite, and unit tests. |
