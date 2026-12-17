// [QJ-ICH] Built-in desktop workbench plugin for Qujiang District ICH Museum.
// Provides quick Chinese task launchers, model profile switcher, and Hub account/sync UI
// delegating credential storage and ETag bootstrap to /opt/qj-ich/client/hub_sync.py.

const plugin = require("@opencode/plugin");
const ui = require("@opencode/ui");

const SYNC_SCRIPT = "/opt/qj-ich/client/hub_sync.py";
const PYTHON_BIN = "python3";

const H2 = Object.freeze({ size: 13, weight: "semibold", lineHeight: 18, color: "text-chrome" });
const BODY = Object.freeze({ size: 12, lineHeight: 18, color: "text-muted", wrap: true });
const LABEL = Object.freeze({ size: 11, lineHeight: 16, color: "text-muted" });
const CARD = Object.freeze({ w: "full", pad: 10, gap: 6, radius: 8, fill: "surface-3" });

const QUICK_TASKS = [
    {
        id: "activity",
        title: "填写活动材料",
        desc: "检查当前活动文件夹，补齐信息后生成活动记录与方案（宋体、不覆写原稿）。",
        profile: "writer",
        prompt: "请以「活动材料专员」身份检查当前文件夹的照片和文档，先列出待确认字段，再生成活动记录与活动方案 .docx。",
    },
    {
        id: "publicity",
        title: "写宣传推文",
        desc: "基于活动素材与馆内非遗名录，撰写公众号推文、新闻通稿或活动预告。",
        profile: "writer",
        prompt: "请以「宣传文案专员」身份，先查看当前文件夹素材并检索馆内名录核对出处，撰写一篇公众号推文（附 3 个备选标题与发布前核对清单）。",
    },
    {
        id: "archive",
        title: "查非遗名录",
        desc: "只读检索 1–10 批非遗名录与街区档案索引，回答问题并逐条标注出处。",
        profile: "fast",
        prompt: "请以「名录台账助手」身份检索馆内非遗名录，回答以下问题并逐条标注 [出处：文件名 · 批次 · 位置]：",
    },
    {
        id: "review",
        title: "校对已有文档",
        desc: "只读核查活动 Word 字体、编号、图片比例、跨页一致与隐私合规。",
        profile: "writer",
        prompt: "请以「材料校对员」身份以只读模式校对当前文件夹中的活动 .docx 成稿，输出格式、事实与隐私核查报告，不要修改原文件。",
    },
];

const PROFILES = [
    { id: "default", label: "默认" },
    { id: "writer", label: "撰稿" },
    { id: "vision", label: "识图(私有)" },
    { id: "fast", label: "快速" },
];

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

    const state = {
        busy: false,
        status: null,
        error: "",
        testChecks: null,
        missingScript: false,
    };

    function redraw() {
        changed.Fire();
    }

    async function runSyncCli(args, stdinObj) {
        const spec = {
            program: PYTHON_BIN,
            args: [SYNC_SCRIPT, ...args],
            timeout: 25,
        };
        if (stdinObj !== undefined) {
            spec.stdin = JSON.stringify(stdinObj);
        }
        let out;
        try {
            out = await Process.RunAsync(spec);
        } catch (err) {
            return { ok: false, error: String(err), missing: false };
        }
        const stdout = (out.stdout || "").trim();
        const stderr = (out.stderr || "").trim();
        if (!out.ok && (stderr.indexOf("No such file") >= 0 || stderr.indexOf("can't open file") >= 0)) {
            return { ok: false, error: I18n.T("status.notInstalled"), missing: true };
        }
        if (stdout) {
            try {
                return JSON.parse(stdout);
            } catch (_) {
                return { ok: out.ok, error: stdout };
            }
        }
        return { ok: out.ok, error: stderr || out.error || `exit ${out.code}` };
    }

    async function refreshStatus() {
        const res = await runSyncCli(["status"]);
        state.missingScript = Boolean(res.missing);
        if (res.ok) {
            state.status = res;
            state.error = "";
            if (res.hub_url && !hubUrlEd.Text()) {
                hubUrlEd.SetText(String(res.hub_url));
            }
        } else {
            state.status = null;
            state.error = res.error || "";
        }
        redraw();
    }

    async function doSync(force) {
        state.busy = true;
        redraw();
        const res = await runSyncCli(force ? ["sync", "--force"] : ["sync"]);
        if (res.ok) {
            try {
                await Server.RequestAsync("POST", "/api/location/reload");
            } catch (_) {}
            await runSyncCli(["flush-audit"]);
            Toast.Success(res.changed ? `已同步模型清单 v${res.manifest_version ?? "?"}` : "当前已是最新模型清单");
        } else {
            Toast.Error("同步失败", res.error || "");
        }
        state.busy = false;
        await refreshStatus();
    }

    async function doLogin() {
        const username = userEd.Text().trim();
        const password = passEd.Text();
        const hubUrl = hubUrlEd.Text().trim();
        if (!username || !password) {
            Toast.Info("请输入用户名和密码");
            return;
        }
        state.busy = true;
        redraw();
        const res = await runSyncCli(["login", "--json-stdin"], { hub_url: hubUrl, username, password });
        passEd.SetText("");
        if (res.ok) {
            Toast.Success("登录成功");
            await refreshStatus();
            if (!res.must_change_password) {
                state.busy = false;
                await doSync(true);
                return;
            }
        } else {
            Toast.Error("登录失败", res.error || "");
        }
        state.busy = false;
        redraw();
    }

    async function doChangePassword() {
        const current_password = curPwEd.Text();
        const new_password = newPwEd.Text();
        if (!current_password || new_password.length < 8) {
            Toast.Info("请输入当前密码及至少 8 位新密码");
            return;
        }
        state.busy = true;
        redraw();
        const res = await runSyncCli(["change-password", "--json-stdin"], { current_password, new_password });
        curPwEd.SetText("");
        newPwEd.SetText("");
        if (res.ok) {
            Toast.Success("密码已更新，正在同步配置");
            await refreshStatus();
            state.busy = false;
            await doSync(true);
            return;
        }
        Toast.Error("修改密码失败", res.error || "");
        state.busy = false;
        redraw();
    }

    async function doTest() {
        state.busy = true;
        redraw();
        const args = ["test"];
        const hu = hubUrlEd.Text().trim();
        if (hu) {
            args.push("--hub-url", hu);
        }
        const res = await runSyncCli(args);
        state.testChecks = Array.isArray(res.checks) ? res.checks : null;
        if (res.ok) {
            Toast.Success("中心与模型链路正常");
        } else {
            Toast.Error("部分检查未通过", res.error || "");
        }
        state.busy = false;
        redraw();
    }

    async function doLogout() {
        state.busy = true;
        redraw();
        await runSyncCli(["logout"]);
        state.testChecks = null;
        Toast.Info("已退出登录");
        state.busy = false;
        await refreshStatus();
    }

    function launchTask(taskItem) {
        if (!Composer.Active()) {
            Toast.Info(I18n.T("toast.openFolderFirst"));
            return;
        }
        try {
            Composer.SetModel("ich", taskItem.profile);
        } catch (_) {}
        Composer.SetText(taskItem.prompt);
        Composer.Focus();
    }

    function switchProfile(profileId) {
        if (!Composer.Active()) {
            Toast.Info(I18n.T("toast.openFolderFirst"));
            return;
        }
        try {
            Composer.SetModel("ich", profileId);
            Toast.Success(`已切换档位：ich/${profileId}`);
        } catch (err) {
            Toast.Error("切换档位失败（请先同步中心清单）", String(err));
        }
    }

    function renderAccountBlock(prefix) {
        const st = state.status;
        if (state.missingScript) {
            return ui.col({ key: `${prefix}-miss`, ...CARD }, [
                ui.text(I18n.T("status.notInstalled"), BODY),
            ]);
        }
        const nodes = [];
        if (st && st.logged_in && st.user) {
            const u = st.user;
            nodes.push(
                ui.text(`${u.display_name || u.username}（${u.username} · ${u.role}）`, H2, { key: `${prefix}-who` }),
                ui.text(
                    `清单 v${st.manifest_version ?? "-"} · 策略 v${st.policy_version ?? "-"} · 待上传审计 ${st.audit_pending ?? 0} 条`,
                    BODY,
                    { key: `${prefix}-meta` }
                )
            );
            if (u.must_change_password) {
                nodes.push(
                    ui.text(I18n.T("status.mustChange"), LABEL, { key: `${prefix}-mcp`, color: "status-warning" }),
                    ui.field({ key: `${prefix}-curpw`, editor: curPwEd, placeholder: "当前密码", secure: true, size: "small" }),
                    ui.field({ key: `${prefix}-newpw`, editor: newPwEd, placeholder: "新密码（至少 8 位）", secure: true, size: "small" }),
                    ui.button({
                        key: `${prefix}-savepw`,
                        text: I18n.T("btn.savePw"),
                        variant: "primary",
                        size: "small",
                        disabled: state.busy,
                        onPress: () => task.spawn(doChangePassword),
                    })
                );
            } else {
                nodes.push(
                    ui.row({ key: `${prefix}-acts`, gap: 6, wrap: true }, [
                        ui.button({
                            key: `${prefix}-sync`,
                            text: I18n.T("btn.sync"),
                            variant: "primary",
                            size: "small",
                            disabled: state.busy,
                            onPress: () => task.spawn(() => doSync(false)),
                        }),
                        ui.button({
                            key: `${prefix}-test`,
                            text: I18n.T("btn.test"),
                            variant: "outline",
                            size: "small",
                            disabled: state.busy,
                            onPress: () => task.spawn(doTest),
                        }),
                        ui.button({
                            key: `${prefix}-logout`,
                            text: I18n.T("btn.logout"),
                            variant: "ghost",
                            size: "small",
                            disabled: state.busy,
                            onPress: () => task.spawn(doLogout),
                        }),
                    ])
                );
            }
        } else {
            nodes.push(
                ui.text(I18n.T("status.signedOut"), BODY, { key: `${prefix}-out` }),
                ui.field({ key: `${prefix}-url`, editor: hubUrlEd, placeholder: "中心 Hub 地址（https://.../ich-hub）", size: "small" }),
                ui.field({ key: `${prefix}-usr`, editor: userEd, placeholder: "用户名", size: "small" }),
                ui.field({ key: `${prefix}-pwd`, editor: passEd, placeholder: "密码", secure: true, size: "small" }),
                ui.row({ key: `${prefix}-lacts`, gap: 6, wrap: true }, [
                    ui.button({
                        key: `${prefix}-login`,
                        text: I18n.T("btn.login"),
                        variant: "primary",
                        size: "small",
                        disabled: state.busy,
                        onPress: () => task.spawn(doLogin),
                    }),
                    ui.button({
                        key: `${prefix}-ltest`,
                        text: I18n.T("btn.test"),
                        variant: "outline",
                        size: "small",
                        disabled: state.busy,
                        onPress: () => task.spawn(doTest),
                    }),
                ])
            );
        }
        if (state.error) {
            nodes.push(ui.text(state.error, LABEL, { key: `${prefix}-err`, color: "status-warning" }));
        }
        if (state.testChecks) {
            for (let i = 0; i < state.testChecks.length; i++) {
                const c = state.testChecks[i];
                nodes.push(
                    ui.text(`${c.ok ? "[OK]" : "[FAIL]"} ${c.name}: ${c.detail}`, LABEL, {
                        key: `${prefix}-chk-${i}`,
                        color: c.ok ? "status-success" : "status-warning",
                    })
                );
            }
        }
        return ui.col({ key: `${prefix}-box`, ...CARD }, nodes);
    }

    function renderPanel(view) {
        const ver = `${changed.Version()}:${state.busy}:${hubUrlEd.Version()}:${userEd.Version()}:${passEd.Version()}:${curPwEd.Version()}:${newPwEd.Version()}:${I18n.Locale().id}`;
        return view.Memo("qj-ich-workbench", ver, () => {
            const taskCards = QUICK_TASKS.map((t) =>
                ui.col({ key: `task-${t.id}`, ...CARD }, [
                    ui.row({ w: "full", align: "center", gap: 6 }, [
                        ui.col({ grow: 1, shrink: true, minW: 0, gap: 2 }, [
                            ui.text(t.title, H2),
                            ui.text(t.desc, BODY),
                        ]),
                        ui.button({
                            key: `go-${t.id}`,
                            text: "开始",
                            variant: "primary",
                            size: "small",
                            onPress: () => launchTask(t),
                        }),
                    ]),
                ])
            );

            const profileButtons = PROFILES.map((p) =>
                ui.button({
                    key: `prof-${p.id}`,
                    text: p.label,
                    variant: "outline",
                    size: "small",
                    onPress: () => switchProfile(p.id),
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

    ctx.AddPanel({
        id: "workbench",
        title: I18n.T("panel.title"),
        description: I18n.T("panel.description"),
        icon: "sparkles",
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
            // fall back to the plugin's Settings page so users can sign in and test first.
            Layout.OpenSettings("account");
            Toast.Info("当前尚未开始对话，已为您打开「非遗中心账号」设置页；发起对话后再输入 /ich 可展开右侧工作台。");
        }
        task.spawn(refreshStatus);
    }

    ctx.AddSettingsPage({
        id: "account",
        title: I18n.T("settings.title"),
        description: I18n.T("settings.description"),
        icon: "user",
        render: (view) => {
            const ver = `${changed.Version()}:${state.busy}:${hubUrlEd.Version()}:${userEd.Version()}:${passEd.Version()}:${curPwEd.Version()}:${newPwEd.Version()}`;
            return view.Memo("qj-ich-settings", ver, () =>
                ui.col({ key: "qj-ich-set-root", w: "full", gap: 12, pad: 4 }, [
                    renderAccountBlock("set"),
                    ui.text("提示：完成登录并开始任意对话后，在输入框执行 /ich 可打开右侧「非遗工作台」快捷任务面板。", LABEL, { key: "set-tip" }),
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

    // Initial silent status load & audit spool flush
    task.spawn(async () => {
        await refreshStatus();
        if (state.status && state.status.logged_in) {
            await runSyncCli(["flush-audit"]);
        }
    });
});
