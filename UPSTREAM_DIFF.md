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
| `packages/desktop/apps/desktop/scripts/package-linux.sh` | P0, P4, UI | Add opt-in `OPENCODE_RUNE_ADD_CPU_DESKTOP=1` CPU fallback launcher, `OPENCODE_RUNE_PACKAGE_SLUG` side-by-side install slug, localized `Name[zh_CN]`/`Comment[zh_CN]` fields, `Categories=Office;Utility;`, optional `OPENCODE_RUNE_DEB_RECOMMENDS`, `libxkbcommon-x11-0` dependency, and `OPENCODE_RUNE_MAINTAINER`. |
| `packages/server/src/options.ts` | P1 | Expose optional `config.system` string on `AppOptions` to select an isolated managed system config directory (e.g. `/etc/qj-ich`). |
| `packages/server/src/routes.ts` | P1 | Forward `options.config?.system` into `Config.configured(...)`. |
| `packages/cli/src/server-process.ts` | P1 | Default `models.fetch` off unless explicitly enabled (`OPENCODE_ENABLE_MODELS_FETCH=1` or `OPENCODE_DISABLE_MODELS_FETCH=0`), and forward `OPENCODE_DISABLE_MODELS_SNAPSHOT` and `OPENCODE_SYSTEM_CONFIG_DIR`. |
| `packages/core/src/plugin/internal.ts` | P3 | Register `QjIchAuditPlugin.Plugin` (opt-in via `QJ_ICH_AUDIT_ENABLED=1`) and add its ID to `guarded` so project config cannot disable it. |
| `packages/desktop/apps/desktop/build.rs` | P4 | Watch `OPENCODE_RUNE_DEFAULT_LOCALE` env var at compile time. |
| `packages/desktop/apps/desktop/src/shell/appearance/language.rs` | P4 | Honor compile-time `OPENCODE_RUNE_DEFAULT_LOCALE` (e.g. `zh`) when no user language preference is stored (non-headless). |
| `packages/desktop/features/updater/src/config_os.rs` | P4 | Add `OPENCODE_DISABLE_AUTOUPDATE` to `disable_env_vars` so self-update stays off when launched with the flag. |
| `packages/desktop/apps/desktop/assets/{icon*,theme.json,themes.json}` | UI | Replace app icons (PNG/ICO/ICNS) with masked circular China ICH emblem and restyle default `oc-2` theme as 「衢江非遗 · 素宣朱印」 (celadon paper + cinnabar crimson light, pine-soot lacquer + bronze-gold dark). |
| `packages/desktop/crates/opencode-ui/src/{themes.rs,themes/web.rs,theme_swatch.rs}` | UI | Read/display branded default theme name 「衢江非遗 · 素宣朱印」 and update its 5-band swatch. |
| `packages/desktop/features/settings/src/{types.rs,host.rs,shell.rs,pages/{about,appearance,console_link,general}.rs}` | UI | Default `Scheme` to `Light`; expose `SettingsHost::brand_emblem`; pin `qj-ich.*` plugin page to top of Settings rail; replace About page with museum emblem/copy (keeping MIT `第三方声明` dialog); remove upstream `opencode.ai` links. |
| `packages/desktop/apps/desktop/src/shell/{view/{mod,draft,splash,titlebar,titlebar/band,settings_window,home/tip,home/projects}.rs,menus/{app_menu,menubar}.rs,commands/mod.rs,perf/panel.rs}` | UI | Replace pixel OpenCode wordmarks with ICH emblem plaque, 「朱丝栏」 top rule, and subtle corner brackets; add titlebar brand chip; hide 75+ provider promo; clean Help menus and `/feedback` link. |
| `packages/desktop/apps/desktop/src/{dialogs/settings/{mod,updater_fallback}.rs,surfaces/{updater,updater_progress}.rs,session/pages/mod.rs,plugin_host/aux_windows/host.rs,workspace/{lifecycle/{keep_awake,launch/boot},servers/{connect_screen/view,sidecar/{cli,version_notice}},system/install}.rs}` | UI | Wire `brand_emblem`, replace connect-screen pixel wordmark, and scrub remaining user-facing `OpenCode` literals/fallbacks. |
| `packages/desktop/crates/win-install/src/product.rs` | UI | Default window/product name to `衢江区非遗馆智能平台` and publisher to `衢江区非物质文化遗产馆`. |
| `packages/desktop/crates/opencode-i18n/locales/{official,rune,fill}/{zh,en,zht}.json` & `packages/desktop/plugins/*/{locales/{,fill/}{zh,en,zht}.json,plugin.toml}` | UI | Scrub user-facing `OpenCode`/`Anomaly` brand names and upstream URLs while preserving all keys and `{{...}}` placeholders; customize key Chinese prompt/menu/about copy. |

## Added Files (Fork-Only)

| Path | Phase | Purpose |
| --- | --- | --- |
| `UPSTREAM_DIFF.md` | P0 | Track all changes relative to `anomalyco/opencode`. |
| `.github/workflows/build-kylin-arm64.yml` | P0, P4 | Build and verify branded `linux-arm64` CLI + Rune desktop `.deb` and `.AppImage` (`glibc <= 2.31`, `qujiang-ich-assistant`) on `ubuntu-24.04-arm`, gated by a tracked-file privacy/secret check. |
| `.github/workflows/check-qj-ich.yml` | P1–P4 | Fast PR/push check on `qj-ich/main`: privacy guard, `packages/qj-ich` & `services/qj-ich-hub` Python tests, synthetic eval grader, desktop plugin manifest/locale/JS validation, Bun typecheck (`core`, `server`, `cli`), and OpenCode v2 schema validation for all 4 roles & agents. |
| `packages/qj-ich/` | P1–P3 | Independent domain harness (`AGENTS.md`, `models-manifest.default.json`, 4 role policies, 4 agents, 4 public skills, `compile_manifest.py`, stdlib CJK `knowledge/` tokenizer & offline `ingest_catalog.py`, `mcp/{docx-tools,archive-search,web-search}`, synthetic `evals/`, stdlib `client/{audit_queue.py,hub_sync.py}`, and unit tests). Zero private assets. |
| `services/qj-ich-hub/` | P3 | Local-only FastAPI + SQLite WAL central hub (Argon2id auth, forced first-login password change, AES-256-GCM bound API sub-key encryption, HS256 JWT + `token_version` revocation, cross-process locked Basalt `keys.json` bridge, ETag bootstrap, strictly metadata-only audit batch ingestion with CSV formula-injection neutralization, zero-CDN Chinese admin UI, and pytest suite). |
| `packages/core/src/plugin/qj-ich-audit.ts` | P3 | Opt-in (`QJ_ICH_AUDIT_ENABLED=1`), non-blocking, strictly metadata-only audit JSONL spooler. |
| `packages/desktop/apps/desktop/assets/brand/ich-emblem-256.png` & `packages/desktop/apps/desktop/src/shell/view/brand.rs` | UI | Embedded `256×256` RGBA circular China ICH emblem and Rune helper components (double-ring medallion, 「朱丝栏」 top rule, corner mounting brackets, draft hero, titlebar chip, connect hero, splash hero). |
| `packages/desktop/plugins/qj-ich/` | P3, UI | Built-in Psychoscript desktop workbench plugin (`new-session.composer.after` 2×2 Chinese quick-task grid + account status bar, `workbench-btn` titlebar entry, side workbench panel, `ich/*` model profile switcher, Hub account login/password-change/sync/connectivity UI, custom `icons/{account,workbench}.svg`, `zh`/`en` locales). |
| `docs/USER_GUIDE_KYLIN.md` | P4 | Generic Chinese installation, usage, privacy, and admin maintenance guide for KylinOS ARM64. |
