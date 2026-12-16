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

## Added Files (Fork-Only)

| Path | Phase | Purpose |
| --- | --- | --- |
| `UPSTREAM_DIFF.md` | P0 | Track all changes relative to `anomalyco/opencode`. |
| `.github/workflows/build-kylin-arm64.yml` | P0 | Build and verify `linux-arm64` CLI + Rune desktop `.deb` and `.AppImage` (`glibc <= 2.31`) on `ubuntu-24.04-arm`, gated by a tracked-file privacy/secret check. |
