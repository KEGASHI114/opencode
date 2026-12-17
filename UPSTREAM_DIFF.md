# Upstream Diff Ledger

Base repository: `anomalyco/opencode` (MIT License, baseline commit `55249ec4`, version `2.5.1`).
Use `[QJ-ICH]` markers in source where the format permits. This ledger also tracks generated files, data and removals.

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

## Audit remediation

### Batch 1 at `25dce1b7` (35 files)

The offline client, Hub and guide were delivered in the preceding commit. Batch 2 consumes their existing file and process contracts.

| Paths | Reason |
| --- | --- |
| `packages/qj-ich/client/audit_queue.py`<br>`packages/qj-ich/client/hub_sync.py` | Bind local sessions and credentials to an account. Verify bootstrap files before a conditional sync and retain unacknowledged audit records in recoverable per-account queues. |
| `packages/qj-ich/config/compile_manifest.py`<br>`packages/qj-ich/defaults/policies.admin.json`<br>`packages/qj-ich/defaults/policies.editor.json`<br>`packages/qj-ich/defaults/policies.readonly.json`<br>`packages/qj-ich/defaults/policies.reviewer.json` | Split system policy and Hub user configuration for four roles. Hide both development agents and restrict external plugins and model routing. |
| `packages/qj-ich/agents/activity-doc.md`<br>`packages/qj-ich/mcp/docx-tools/engine.py`<br>`packages/qj-ich/mcp/docx-tools/requirements.txt`<br>`packages/qj-ich/mcp/docx-tools/server.py` | Constrain document paths and editing privileges. Align template handling and preview dependencies with the activity workflow. |
| `packages/qj-ich/knowledge/scripts/ingest_catalog.py`<br>`packages/qj-ich/mcp/archive-search/engine.py`<br>`packages/qj-ich/mcp/archive-search/server.py` | Align catalog ingestion, search, tokenizer loading and offline fallback behavior. |
| `packages/qj-ich/mcp/web-search/engine.py`<br>`packages/qj-ich/mcp/web-search/server.py` | Constrain outbound searches and report service errors through MCP. |
| `packages/qj-ich/evals/graders/activity_docx.py`<br>`packages/qj-ich/evals/run_eval.py`<br>`packages/qj-ich/tests/test_archive_search.py`<br>`packages/qj-ich/tests/test_client_sync.py`<br>`packages/qj-ich/tests/test_docx_tools.py`<br>`packages/qj-ich/tests/test_evals.py`<br>`packages/qj-ich/tests/test_manifest.py`<br>`packages/qj-ich/tests/test_web_search.py` | Exercise role compilation, account switching, document, catalog and search behavior with synthetic fixtures and grading. |
| `services/qj-ich-hub/qj_ich_hub/app.py`<br>`services/qj-ich-hub/qj_ich_hub/config.py`<br>`services/qj-ich-hub/qj_ich_hub/db.py`<br>`services/qj-ich-hub/qj_ich_hub/key_bridge.py`<br>`services/qj-ich-hub/qj_ich_hub/security.py`<br>`services/qj-ich-hub/run.py` | Enforce authentication, key lifecycle and bootstrap ownership. Validate audit ingestion and harden persistent storage. |
| `services/qj-ich-hub/tests/browser_smoke.py`<br>`services/qj-ich-hub/tests/test_hub.py`<br>`services/qj-ich-hub/web/index.html` | Update the administrator interface and exercise Hub and browser workflows. |
| `docs/USER_GUIDE_KYLIN.md`<br>`services/qj-ich-hub/README.md` | Document installation, login, password changes, offline operation and Hub administration. |

### Batch 2 (69 files)

| Paths | Reason |
| --- | --- |
| `packages/cli/src/services/service-config.ts`<br>`packages/cli/src/services/service-registration.ts`<br>`packages/desktop/apps/desktop/scripts/package-linux.sh`<br>`packages/desktop/apps/desktop/src/workspace/servers/sidecar/cli.rs`<br>`packages/desktop/apps/desktop/src/workspace/servers/sidecar/mod.rs`<br>`packages/desktop/apps/desktop/src/workspace/servers/sidecar/probe.rs`<br>`packages/desktop/apps/desktop/src/workspace/servers/sidecar/service.rs`<br>`packages/desktop/apps/desktop/src/workspace/servers/sidecar/shell_env.rs` | P0-01, P2-20. Route both Linux entries through the optional wrapper. Preserve managed environment roots, stamp registrations and verify content-addressed CLI stages before reuse. |
| `packages/core/src/agent.ts`<br>`packages/core/src/config.ts`<br>`packages/core/src/config/plugin/agent.ts`<br>`packages/core/src/config/qj-ich.ts`<br>`packages/core/src/model-resolver.ts` | P0-04, P0-06, P1-01. Separate managed model sources before merging, recheck resolved routes and current Hub credentials, and redirect hidden development agents to the visible default. |
| `packages/core/src/plugin/internal.ts`<br>`packages/core/src/plugin/supervisor.ts` | P0-05. Protect the six configuration plugins alongside the three existing guarded IDs when enforcing managed policies. |
| `packages/core/src/permission.ts`<br>`packages/core/src/plugin/qj-ich-audit.ts` | P1-17, P2-01, P2-02. Record final denials once, match the client spool precedence, associate session and tool events with a pseudonymous owner, and rate-limit I/O warnings. |
| `packages/desktop/apps/desktop/src/dialogs/connect.rs`<br>`packages/desktop/apps/desktop/src/session/composer/pickers/mod.rs`<br>`packages/desktop/apps/desktop/src/session/events/invalidate.rs`<br>`packages/desktop/crates/session-view/src/pickers/host.rs`<br>`packages/desktop/crates/session-view/src/pickers/mod.rs`<br>`packages/desktop/features/connect/src/picker_reads.rs` | P1-02, P3-04. Refresh catalogs by active directory and reconcile old primary choices only when the correct projection is loaded. |
| `packages/desktop/apps/desktop/src/plugin_host/native/browser/composer.rs`<br>`packages/desktop/crates/opencode-plugin-runtime/src/generated/services/composer.rs`<br>`packages/desktop/crates/opencode-plugin-spec/contract.json`<br>`packages/desktop/crates/opencode-plugin-spec/docs/api.md`<br>`packages/desktop/crates/opencode-plugin-spec/src/generated/registry.rs`<br>`packages/desktop/crates/opencode-plugin-spec/src/generated/services.rs`<br>`packages/desktop/plugins/opencode.d.ts`<br>`packages/desktop/plugins/plugin.schema.json` | P1-04, P1-05, P1-06. Extend the desktop contract to 1.22 with SetAgent, IsAgent, TrySetModel and RefreshCatalogs. Preserve SetModel and align the generated bindings, schema and documentation. |
| `packages/desktop/apps/desktop/src/plugin_host/ui/titlebar_pill.rs`<br>`packages/desktop/plugins/qj-ich/init.js`<br>`packages/desktop/plugins/qj-ich/locales/en.json`<br>`packages/desktop/plugins/qj-ich/locales/zh.json`<br>`packages/desktop/plugins/qj-ich/plugin.toml` | P0-06, P1-04 through P1-09, P1-17, P2-02, P3-05, P3-07. Bind cards to agent and profile, preserve drafts, check selection after dispatch, manage login and local reload, expose repair and diagnostics, and schedule audit uploads with backoff. |
| `packages/desktop/apps/desktop/assets/theme.json`<br>`packages/desktop/apps/desktop/assets/themes.json`<br>`packages/desktop/apps/desktop/src/shell/view/brand.rs`<br>`packages/desktop/apps/desktop/src/shell/view/draft.rs`<br>`packages/desktop/crates/opencode-ui/src/palette.rs` | P2-16, P3-01, P3-02, P3-06. Scroll compact draft content, render a Web seal, map the default Kit palette, and improve dark label contrast. |
| `packages/desktop/plugins/updater/init.js`<br>`packages/desktop/plugins/updater/locales/en.json`<br>`packages/desktop/plugins/updater/locales/fill/zh.json`<br>`packages/desktop/plugins/updater/locales/zh.json`<br>`packages/desktop/plugins/updater/whatsnew.js` | P2-17, P3-05. Use bundled release information and localize managed-update notices. |
| `packages/desktop/apps/desktop/src/dialogs/settings/mod.rs`<br>`packages/desktop/apps/desktop/src/shell/commands/mod.rs`<br>`packages/desktop/apps/desktop/src/shell/commands/order.rs`<br>`packages/desktop/apps/desktop/src/shell/narrow.rs`<br>`packages/desktop/features/connect/src/steps/auth.rs`<br>`packages/desktop/features/connect/src/steps/mod.rs`<br>`packages/desktop/features/narrow/src/host.rs`<br>`packages/desktop/features/narrow/src/tabs.rs`<br>`packages/desktop/features/settings/src/pages/about.rs`<br>`packages/desktop/features/settings/src/pages/general.rs`<br>`packages/desktop/features/tips/src/lib.rs`<br>`packages/desktop/features/tips/src/queue.rs`<br>`packages/desktop/scripts/cursor-allow.txt` | P3-03, P3-05. Route help to About and remove unrelated promotion, installation and feedback links. Keep the license viewer and synchronize command and cursor inventories. |
| `packages/desktop/crates/opencode-i18n/locales/official/en.json`<br>`packages/desktop/crates/opencode-i18n/locales/official/zh.json`<br>`packages/desktop/crates/opencode-i18n/locales/rune/en.json`<br>`packages/desktop/crates/opencode-i18n/locales/rune/zh.json` | P3-03 through P3-05. Correct selector defaults, brand spacing, privacy wording, help and local update text without dropping locale keys. |
| `.github/workflows/build-kylin-arm64.yml`<br>`.github/workflows/check-qj-ich.yml`<br>`.github/workflows/qj-ich-privacy.py`<br>`.github/workflows/qj-ich-smoke.py`<br>`.github/workflows/qj-ich-workbench.mjs` | P0-01, P0-04, P2-19 through P2-21. Run shared fail-closed privacy checks, Python 3.8 offline layout checks, workbench and guardrail checks, and ARM64 service and gateway probes. Verify release channels, checksums and both installed launchers. |
| `UPSTREAM_DIFF.md` | Record both audit batches and their verification boundaries. |

### Integration notes

- The Server HTTP API and reload route are unchanged. An empty successful reload response is valid. The desktop pins changes to its own sidecar and refreshes catalogs after acknowledgement.
- In a split installation with a provider deny list, Core accepts the Hub user document only with matching bootstrap metadata, account, cache and key digests. These files rely on local OS permissions. They provide consistency checks and have no independent signature.
- The queue reader consumes the shared spool. Core prefixes event IDs with the owner digest and isolates completions observed under a different account in sibling `.held` files for administrator review. The existing client does not import these files. Switching accounts and appending audit events are separate operations.
- Rebuild both binaries together. ARM64 CI checks the plugin contract and packaged service against a local synthetic gateway. Verify the actual launcher, permissions, offline rendering, account changes and authorized model requests on the target VM before distribution.
