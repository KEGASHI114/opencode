// [QJ-ICH] Built-in desktop workbench plugin for Qujiang District ICH Museum.
// Provides quick Chinese task launchers, model profile switcher, and Hub account/sync UI
// delegating credential storage and ETag bootstrap to /opt/qj-ich/client/hub_sync.py.

const plugin = require("@opencode/plugin");
const ui = require("@opencode/ui");

const SYNC_SCRIPT = "/opt/qj-ich/client/hub_sync.py";
const PYTHON_BIN = "python3";

const H2 = Object.freeze({ size: 13, weight: "semibold", lineHeight: 18, color: "text-strong" });
const BODY = Object.freeze({ size: 12, lineHeight: 18, color: "text-muted", wrap: true });
const LABEL = Object.freeze({ size: 11, lineHeight: 16, color: "text-muted" });
const CARD = Object.freeze({ w: "full", pad: 12, gap: 8, radius: 10, fill: "surface-1", border: "border-base", borderWidth: 1 });

const QUICK_TASKS = [
    { id: "activity", agent: "活动材料专员", profile: "writer", tone: "accent" },
    { id: "publicity", agent: "宣传文案专员", profile: "writer", tone: "status-warning" },
    { id: "archive", agent: "名录台账助手", profile: "default", tone: "status-info" },
    { id: "review", agent: "材料校对员", profile: "writer", tone: "status-success" },
];
const PROFILES = ["default", "writer", "vision", "fast"];

module.exports = plugin.defineWindow((ctx) => {
    const I18n = ctx.GetService("I18n");
    const Composer = ctx.GetService("Composer");
    const Layout = ctx.GetService("Layout");
    const Process = ctx.GetService("Process");
    const Server = ctx.GetService("Server");
    const Sessions = ctx.GetService("Sessions");
    const Toast = ctx.GetService("Toast");
    const changed = ctx.CreateSignal();

    const hubUrlEd = ctx.CreateEditor("");
    const userEd = ctx.CreateEditor("");
    const passEd = ctx.CreateEditor("");
    const curPwEd = ctx.CreateEditor("");
    const newPwEd = ctx.CreateEditor("");

    const Servers = ctx.GetService("Servers");
    const state = {
        busy: false, status: null, error: "", activation: "", syncFailure: "", testChecks: null,
        lastPrompt: "", confirmStop: false, timer: null, delay: 300, flushing: false, pickSeq: 0,
    };
    let titlebarItem = null;

    function redraw() {
        changed.Fire();
        if (titlebarItem) titlebarItem.Refresh();
    }

    function local() {
        return Server.IsLive() && Server.IsLocal() && Servers.Current() === "local";
    }

    function phase() {
        const st = state.status;
        if (!st || !st.logged_in) return "out";
        if (st.must_change_password || (st.user && st.user.must_change_password)) return "change";
        if (st.role_mismatch) return "mismatch";
        if (!st.has_api_key) return "key";
        if (state.activation || state.syncFailure || st.sync_error) return "error";
        return "ready";
    }

    function identity() {
        const st = state.status;
        if (!st || !st.logged_in || !st.user) return "";
        return st.user.username + " · " + (st.role || st.user.role);
    }

    function notices() {
        const st = state.status;
        const items = [];
        if (st && st.logged_in) {
            if (phase() === "change") items.push(I18n.T("status.mustChange"));
            if (st.role_mismatch) items.push(st.error || st.sync_error || I18n.T("status.mismatch") + " --role " + st.role);
            if (st.installed_role_unknown) items.push(I18n.T("status.upgrade"));
            if (st.role_capped) items.push(I18n.T("status.capped") + " (" + st.installed_role + ")");
            if (st.has_api_key === false && phase() !== "change") items.push(I18n.T("status.key"));
            if (st.sync_error && items.indexOf(st.sync_error) < 0) items.push(I18n.T("status.sync") + " · " + st.sync_error);
        }
        if (st && st.audit_dead_letters > 0) items.push(I18n.T("status.dead") + " · " + st.audit_dead_letters);
        if (state.activation) items.push(state.activation);
        if (state.syncFailure && st && !st.sync_error && items.indexOf(state.syncFailure) < 0) items.push(state.syncFailure);
        if (state.error && items.indexOf(state.error) < 0) items.push(state.error);
        return items;
    }

    async function runSyncCli(args, input) {
        const cmd = args[0];
        const spec = {
            program: PYTHON_BIN,
            args: [SYNC_SCRIPT, ...args],
            timeout: cmd === "status" ? 15 : (cmd === "logout" || cmd === "flush-audit" ? 30 : 75),
        };
        if (input !== undefined) spec.stdin = JSON.stringify(input);
        let out;
        try {
            out = await Process.RunAsync(spec);
            // Business errors (exit 1) also carry a complete response, including self-test results.
            const result = JSON.parse(out.stdout);
            if (result && typeof result === "object" && typeof result.ok === "boolean") {
                result.ok = result.ok && out.ok === true && out.code === 0;
                if (!result.ok && !result.error) result.error = I18n.T("status.failed");
                return result;
            }
        } catch (_) {
            if (out && out.timedOut) return { ok: false, error: I18n.T("status.timeout") };
            if (!out || (out.stderr || "").indexOf("can't open file") >= 0) {
                return { ok: false, error: I18n.T("status.notInstalled") };
            }
        }
        return { ok: false, error: I18n.T("status.failed") };
    }

    async function refreshStatus() {
        const result = await runSyncCli(["status"]);
        state.status = result.ok ? result : null;
        if (!result.ok) state.error = result.error;
        if (result.ok && !result.logged_in) {
            state.activation = "";
            state.syncFailure = "";
        }
        if (result.hub_url && !hubUrlEd.Text()) hubUrlEd.SetText(result.hub_url);
        if (phase() === "out" || phase() === "change") {
            if (state.timer) state.timer.cancel();
            state.timer = null;
            state.delay = 300;
        } else if (!state.timer && !state.flushing) {
            scheduleFlush();
        }
        redraw();
    }

    function scheduleFlush() {
        if (state.timer) state.timer.cancel();
        state.timer = task.delay(state.delay, async () => {
            state.timer = null;
            if (state.busy) {
                scheduleFlush();
                return;
            }
            await flushAudit();
        });
    }

    async function flushAudit() {
        if (state.flushing || phase() === "out" || phase() === "change") return;
        state.flushing = true;
        try {
            const res = await runSyncCli(["flush-audit"]);
            state.delay = res.ok && !(res.errors && res.errors.length) ? 300 : Math.min(1800, state.delay * 2);
            await refreshStatus();
        } finally {
            state.flushing = false;
            if (phase() !== "out" && phase() !== "change") scheduleFlush();
        }
    }

    async function perform(action) {
        if (state.busy || state.flushing) {
            Toast.Info(I18n.T("status.busy"));
            return;
        }
        state.busy = true;
        state.error = "";
        redraw();
        try {
            await action();
        } catch (_) {
            state.error = I18n.T("status.failed");
            Toast.Error(state.error);
        } finally {
            state.busy = false;
            redraw();
        }
    }

    async function failure(result) {
        state.error = result.error;
        if (result.status === 401) {
            state.error += " · " + I18n.T("status.expired");
            state.activation = I18n.T("status.expired");
        }
        await refreshStatus();
        Toast.Error(state.error);
    }

    async function sync(force) {
        if (phase() === "out" || phase() === "change" || phase() === "mismatch") {
            Layout.OpenSettings("account");
            Toast.Info(I18n.T("badge." + phase()));
            return;
        }
        const res = await runSyncCli(force ? ["sync", "--force", "--skip-reload"] : ["sync", "--skip-reload"]);
        if (!res.ok) {
            await failure(res);
            if (state.status && state.status.logged_in) state.syncFailure = res.error;
            return;
        }
        state.syncFailure = "";
        if (force || res.changed === true) {
            state.activation = I18n.T("status.remote");
            if (local()) {
                state.activation = I18n.T("status.reload");
                try {
                    const reply = await Server.RequestAsync("POST", "/api/location/reload", undefined, { server: "local" });
                    // The v2 endpoint normally returns 204. Check any explicit acknowledgement as well.
                    const applied = reply.json ? reply.json.ok === true : !(reply.text || "").trim();
                    if (reply.ok && applied && local() && Composer.RefreshCatalogs()) state.activation = "";
                } catch (_) {
                    state.activation = I18n.T("status.reload");
                }
            }
        }
        await refreshStatus();
        if (state.activation) Toast.Error(state.activation);
        else if (res.has_api_key === false || phase() === "key") Toast.Info(I18n.T("status.key"));
        else if (phase() === "ready") Toast.Success(I18n.T(res.changed || force ? "status.loaded" : "status.latest"));
        await flushAudit();
    }

    async function doSync(force) {
        await perform(async () => {
            await refreshStatus();
            await sync(force);
        });
    }

    // Pin both reads and interrupts to the bundled server, even if the active tab changes.
    async function activeSessions() {
        const reply = await Server.RequestAsync("GET", "/api/session/active", undefined, { server: "local" });
        if (!reply.ok || !reply.json || !reply.json.data) return null;
        return Object.keys(reply.json.data);
    }

    async function idleBeforeSwitch(stop) {
        const ids = await activeSessions();
        if (!ids) {
            state.error = I18n.T("status.unavailable");
            return false;
        }
        if (!ids.length) return true;
        if (!stop) {
            state.error = I18n.T("status.running");
            state.confirmStop = true;
            return false;
        }
        for (let i = 0; i < ids.length; i++) {
            const path = "/api/session/" + Server.EncodeUri(ids[i]) + "/interrupt?resume=false";
            const reply = await Server.RequestAsync("POST", path, undefined, { server: "local" });
            if (!reply.ok) {
                state.error = I18n.T("status.running");
                return false;
            }
        }
        const remaining = await activeSessions();
        if (remaining && !remaining.length) return true;
        state.error = I18n.T("status.running");
        return false;
    }

    async function authenticate(change) {
        const username = userEd.Text().trim();
        if (change ? !curPwEd.Text() || newPwEd.Text().length < 8 : !username || !passEd.Text()) {
            Toast.Info(I18n.T(change ? "form.invalidNew" : "form.invalid"));
            return;
        }
        if (!change && !(await idleBeforeSwitch(state.confirmStop))) return;
        state.confirmStop = false;
        const input = change
            ? { current_password: curPwEd.Text(), new_password: newPwEd.Text() }
            : { hub_url: hubUrlEd.Text().trim(), username, password: passEd.Text() };
        passEd.SetText("");
        curPwEd.SetText("");
        newPwEd.SetText("");
        const res = await runSyncCli([change ? "change-password" : "login", "--json-stdin"], input);
        if (!res.ok) {
            await failure(res);
            return;
        }
        state.testChecks = null;
        state.activation = "";
        await refreshStatus();
        if (!res.must_change_password && phase() !== "mismatch" && phase() !== "change") await sync(true);
    }

    async function doLogout() {
        // A forced-change account is never allowed to start work. Keep its logout
        // available even when the local server is disconnected.
        if (phase() !== "change" && !(await idleBeforeSwitch(state.confirmStop))) return;
        state.confirmStop = false;
        await flushAudit();
        const res = await runSyncCli(["logout"]);
        if (!res.ok) {
            await failure(res);
            return;
        }
        curPwEd.SetText("");
        newPwEd.SetText("");
        state.testChecks = null;
        state.activation = "";
        state.lastPrompt = "";
        await refreshStatus();
        if (local()) Composer.RefreshCatalogs();
        Toast.Info(I18n.T(res.remote_revoked === false ? "status.revocation" : "status.logout"));
    }

    async function doTest() {
        await perform(async () => {
            const url = hubUrlEd.Text().trim();
            const res = await runSyncCli(url ? ["test", "--hub-url", url] : ["test"]);
            state.testChecks = Array.isArray(res.checks) ? res.checks : null;
            if (res.ok) Toast.Success(I18n.T("status.testOk"));
            else Toast.Error(I18n.T("status.testFailed"), res.error);
        });
    }

    function canChoose() {
        if (state.busy || phase() !== "ready" || !local()) {
            Layout.OpenSettings("account");
            Toast.Info(I18n.T(state.busy ? "status.busy" : (!local() ? "status.local" : "badge." + phase())));
            return false;
        }
        if (Composer.Active()) return true;
        Toast.Info(I18n.T("toast.openFolderFirst"));
        return false;
    }

    function launchTask(item) {
        if (!canChoose()) return;
        const st = state.status;
        const role = st.role_capped ? st.installed_role : st.role;
        if (item.id === "activity" && (role === "readonly" || role === "reviewer")) {
            Toast.Info(I18n.T("status.restricted"));
            return;
        }
        const draft = Composer.Text();
        if (draft.trim() && draft !== state.lastPrompt) {
            Toast.Info(I18n.T("status.draft"));
            return;
        }
        const agent = Composer.SetAgent(item.agent);
        const model = agent && Composer.TrySetModel("ich", item.profile);
        state.lastPrompt = I18n.T("task." + item.id + ".prompt");
        Composer.SetText(state.lastPrompt);
        Composer.Focus();
        const prompt = state.lastPrompt;
        const seq = ++state.pickSeq;
        if (!agent || !model) {
            Toast.Info(I18n.T("status.pick"));
            return;
        }
        // Picker mutations are queued via app.later; poll briefly so slower frames finish committing.
        task.spawn(async () => {
            const ok = await confirmCommit(seq, () => {
                const chosen = Composer.Model();
                return Composer.IsAgent(item.agent) && chosen && chosen.providerId === "ich" &&
                    chosen.modelId === item.profile && Composer.Text().trim() === prompt.trim();
            });
            if (seq !== state.pickSeq) return;
            if (ok) {
                Toast.Success(I18n.T("task." + item.id + ".title"), item.agent + " · ich/" + item.profile);
                return;
            }
            Toast.Info(I18n.T("status.pick"));
        });
    }

    async function confirmCommit(seq, check) {
        for (let i = 0; i < 10; i++) {
            await (i === 0 ? task.wait() : task.wait(0.05));
            if (seq !== state.pickSeq) return false;
            if (check()) return true;
        }
        return false;
    }

    function switchProfile(id) {
        if (!canChoose()) return;
        const accepted = Composer.TrySetModel("ich", id);
        const seq = ++state.pickSeq;
        if (!accepted) {
            Toast.Info(I18n.T("status.model"));
            return;
        }
        task.spawn(async () => {
            const ok = await confirmCommit(seq, () => {
                const chosen = Composer.Model();
                return chosen && chosen.providerId === "ich" && chosen.modelId === id;
            });
            if (seq !== state.pickSeq) return;
            if (ok) {
                Toast.Success(I18n.T("profile." + id), "ich/" + id);
                return;
            }
            Toast.Info(I18n.T("status.model"));
        });
    }

    function renderAccountBlock(prefix) {
        const st = state.status;
        const nodes = [];
        function button(key, action, primary) {
            return ui.button({
                key: prefix + "-" + key, text: I18n.T("btn." + key),
                variant: primary ? "primary" : "outline", size: "small", disabled: state.busy,
                onPress: () => task.spawn(action),
            });
        }
        function field(key, editor, secure) {
            return ui.field({ key: prefix + "-" + key, editor, placeholder: I18n.T("form." + key), secure, size: "small" });
        }
        if (phase() !== "out") {
            nodes.push(ui.text(identity(), H2));
            nodes.push(ui.text(I18n.T("meta.manifest") + " " + (st.manifest_version || "–") + " · " +
                I18n.T("meta.policy") + " " + (st.policy_version || "–") + " · " +
                I18n.T("meta.pending") + " " + (st.audit_pending || 0), BODY));
        } else {
            nodes.push(ui.text(I18n.T("status.signedOut"), H2));
        }
        notices().forEach((message, i) => {
            nodes.push(ui.text(message, { ...BODY, color: "status-warning" }, { key: prefix + "-notice-" + i }));
        });
        const actions = [];
        if (phase() === "out") {
            nodes.push(ui.text(I18n.T("form.hub"), LABEL), field("url", hubUrlEd, false),
                field("user", userEd, false), field("password", passEd, true));
            actions.push(button(state.confirmStop ? "stopLogin" : "login", () => perform(() => authenticate(false)), true));
        } else {
            if (phase() === "change") {
                nodes.push(field("current", curPwEd, true), field("new", newPwEd, true));
                actions.push(button("savePw", () => perform(() => authenticate(true)), true));
            } else if (phase() !== "mismatch") {
                actions.push(button("sync", () => doSync(false), true), button("force", () => doSync(true)));
            }
            actions.push(button(state.confirmStop ? "stopLogout" : "logout", () => perform(doLogout)));
        }
        if (phase() !== "change") actions.push(button("test", doTest));
        nodes.push(ui.row({ key: prefix + "-actions", gap: 6, wrap: true }, actions));
        if (state.testChecks) {
            state.testChecks.forEach((c, i) => {
                const optional = c.required === false;
                const label = I18n.T(optional ? "check.optional" : "check.required");
                const mark = c.ok ? "✓" : (optional ? "–" : "×");
                nodes.push(ui.text(mark + " " + label + " · " + c.name + " · " + (c.detail || ""),
                    { ...BODY, color: c.ok ? "status-success" : (optional ? "text-muted" : "status-warning") },
                    { key: prefix + "-check-" + i }));
            });
        }
        return ui.col({ key: prefix + "-box", ...CARD }, nodes);
    }

    function renderPanel(view) {
        const ver = `${changed.Version()}:${state.busy}:${hubUrlEd.Version()}:${userEd.Version()}:${passEd.Version()}:${curPwEd.Version()}:${newPwEd.Version()}:${I18n.Locale().id}`;
        return view.Memo("qj-ich-workbench", ver, () => {
            const taskCards = QUICK_TASKS.map((t) =>
                ui.col({ key: `task-${t.id}`, ...CARD }, [
                    ui.row({ w: "full", align: "center", gap: 6 }, [
                        ui.col({ grow: 1, shrink: true, minW: 0, gap: 2 }, [
                            ui.text(I18n.T("task." + t.id + ".title"), H2),
                            ui.text(I18n.T("task." + t.id + ".desc"), BODY),
                        ]),
                        ui.button({
                            key: `go-${t.id}`,
                            text: I18n.T("btn.start"),
                            variant: "primary",
                            size: "small",
                            onPress: () => launchTask(t),
                        }),
                    ]),
                ])
            );

            const profileButtons = PROFILES.map((p) =>
                ui.button({
                    key: `prof-${p}`,
                    text: I18n.T("profile." + p),
                    variant: "outline",
                    size: "small",
                    onPress: () => switchProfile(p),
                })
            );

            return ui.col({ key: "qj-ich-root", w: "full", h: "full", pad: 12, gap: 10, scrollY: true }, [
                ui.text(I18n.T("section.tasks"), H2, { key: "hd-tasks" }),
                ...taskCards,
                ui.divider({ key: "div-1" }),
                ui.text(I18n.T("section.models"), H2, { key: "hd-models" }),
                ui.row({ key: "prof-row", gap: 6, wrap: true }, profileButtons),
                ui.divider({ key: "div-2" }),
                ui.text(I18n.T("section.account"), H2, { key: "hd-account" }),
                renderAccountBlock("panel"),
            ]);
        });
    }

    function renderDraftCard(t) {
        return ui.row(
            {
                key: `draft-task-${t.id}`,
                grow: 1,
                shrink: true,
                minW: 0,
                pad: 12,
                gap: 10,
                radius: 10,
                fill: "surface-1",
                hover: "surface-hover",
                press: "surface-selected",
                border: "border-base",
                borderWidth: 1,
                align: "center",
                focusable: true,
                onPress: () => launchTask(t),
            },
            [
                ui.col({ w: 3, h: 34, radius: 2, fill: t.tone }, []),
                ui.col({ grow: 1, shrink: true, minW: 0, gap: 2 }, [
                    ui.row({ align: "center", gap: 6 }, [
                        ui.text(I18n.T("task." + t.id + ".title"), { size: 13.5, weight: "semibold", lineHeight: 19, color: "text-strong" }),
                        ui.text(I18n.T("task." + t.id + ".tag"), { size: 10.5, lineHeight: 15, color: "text-faint" }),
                    ]),
                    ui.text(I18n.T("task." + t.id + ".short"), { size: 12, lineHeight: 17, color: "text-muted", wrap: true }),
                ]),
                ui.text("→", { size: 13, lineHeight: 18, color: "text-faint" }),
            ]
        );
    }

    function renderDraftStatus() {
        const current = phase();
        const items = [
            ui.col({ w: 6, h: 6, radius: 3, fill: current === "ready" ? "status-success" : "status-warning" }, []),
            ui.col({ grow: 1, shrink: true, minW: 0 }, [
                ui.text(I18n.T("badge." + current) + " " + identity(), BODY),
            ]),
        ];
        if (current === "ready" || current === "key" || current === "error") {
            items.push(ui.button({ key: "draft-sync-btn", text: I18n.T("btn.sync"), variant: "ghost", size: "small",
                disabled: state.busy, onPress: () => task.spawn(() => doSync(false)) }));
        }
        items.push(ui.button({
            key: "draft-account", text: I18n.T(current === "out" ? "btn.signInFull" : "btn.accountSettings"),
            variant: "outline", size: "small", onPress: () => {
                Layout.OpenSettings("account");
                task.spawn(refreshStatus);
            },
        }));
        return ui.row({ key: "draft-status", w: "full", wrap: true, pad: 9, gap: 8, align: "center" }, items);
    }

    function renderDraftQuickTasks(view) {
        const narrow = Boolean(Layout.Narrow());
        const ver = `${changed.Version()}:${state.busy}:${narrow}:${I18n.Locale().id}`;
        return view.Memo("qj-ich-draft-tasks", ver, () => {
            const grid = narrow
                ? ui.col({ key: "draft-grid-col", w: "full", gap: 8 }, QUICK_TASKS.map(renderDraftCard))
                : ui.col({ key: "draft-grid", w: "full", gap: 10 }, [
                      ui.row({ key: "draft-row-0", w: "full", gap: 10 }, [
                          renderDraftCard(QUICK_TASKS[0]),
                          renderDraftCard(QUICK_TASKS[1]),
                      ]),
                      ui.row({ key: "draft-row-1", w: "full", gap: 10 }, [
                          renderDraftCard(QUICK_TASKS[2]),
                          renderDraftCard(QUICK_TASKS[3]),
                      ]),
                  ]);
            const bar = renderDraftStatus();
            const items = [grid];
            if (bar) {
                items.push(bar);
            }
            return ui.col({ key: "draft-ich-wrap", w: "full", gap: 10 }, items);
        });
    }

    ctx.AddSlot({
        id: "draft-quick-tasks",
        at: "new-session.composer.after",
        order: 1,
        render: (view) => renderDraftQuickTasks(view),
    });

    titlebarItem = ctx.AddTitlebarItem({
        id: "workbench-btn",
        show() {
            const current = phase();
            const label = I18n.T("badge." + current);
            return {
                label,
                title: label + (identity() ? " · " + identity() : ""),
                icon: current === "ready" ? "workbench" : "account",
            };
        },
        run() {
            openWorkbench();
        },
    });

    ctx.AddPanel({
        id: "workbench",
        title: I18n.T("panel.title"),
        description: I18n.T("panel.description"),
        icon: "workbench",
        order: 5,
        width: 340,
        launcher: true,
        render: (view) => renderPanel(view),
        onFocus: () => task.spawn(refreshStatus),
    });

    function openWorkbench() {
        const routed = Sessions.Routed();
        if (routed && routed.id) {
            Layout.OpenPanel("workbench", { sessionId: routed.id });
        } else {
            // Session side panels require an active session; on the blank draft screen,
            // open the central account Settings page so staff can sign in right away.
            Layout.OpenSettings("account");
        }
        task.spawn(refreshStatus);
    }

    ctx.AddSettingsPage({
        id: "account",
        title: I18n.T("settings.title"),
        description: I18n.T("settings.description"),
        icon: "account",
        render: (view) => {
            const ver = `${changed.Version()}:${state.busy}:${hubUrlEd.Version()}:${userEd.Version()}:${passEd.Version()}:${curPwEd.Version()}:${newPwEd.Version()}:${I18n.Locale().id}`;
            return view.Memo("qj-ich-settings", ver, () =>
                ui.col({ key: "qj-ich-set-root", w: "full", gap: 12, pad: 4 }, [
                    renderAccountBlock("set"),
                    ui.text(I18n.T("settings.hint"), LABEL, { key: "set-tip" }),
                ])
            );
        },
    });

    ctx.AddCommand({
        id: "open",
        title: I18n.T("command.open.title"),
        description: I18n.T("panel.description"),
        slash: { name: "ich", arguments: false },
        run: () => openWorkbench(),
    });

    ctx.AddCommand({
        id: "sync",
        title: I18n.T("command.sync.title"),
        run: () => task.spawn(() => doSync(false)),
    });

    ctx.AddCommand({
        id: "test",
        title: I18n.T("command.test.title"),
        run: () => {
            openWorkbench();
            task.spawn(doTest);
        },
    });

    task.spawn(async () => {
        await refreshStatus();
        await flushAudit();
    });
});
