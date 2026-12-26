// [QJ-ICH] Drive the real CommonJS entry with deterministic host replies and a manual frame clock.
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { randomUUID } from "node:crypto"
import { runInNewContext } from "node:vm"

const notes = {}
runInNewContext(readFileSync("packages/desktop/plugins/updater/whatsnew.js", "utf8"), { module: notes })
const [, changes] = notes.exports.init({ version: "2.5.1-qj.2", previousVersion: "2.5.1-qj.1" })
assert.equal(changes.length, 1)
assert.equal(changes[0].type, "mark-seen")

const read = (file) => readFileSync("packages/desktop/plugins/qj-ich/" + file, "utf8")
const strings = JSON.parse(read("locales/zh.json"))
const user = { username: "example", role: "editor" }
const status = { ok: true, logged_in: true, role: user.role, user, has_api_key: true, audit_pending: 0 }
const replies = { status, sync: { ok: true, changed: false }, "flush-audit": { ok: true, status } }
const pending = []
const timers = []
const events = {}
let now = 0
const calls = []
const notices = []
const commands = {}
const cards = {}
let titlebar
let panel
let account
let local = true
let reload = { ok: true, status: 204, text: "" }
let draft = ""
let agent
let model
let ready = true
let agentListed = true
let agentApplied = true
let reloads = 0
let refreshes = 0
let running = false
let interrupts = 0
let commitDelay = 0
const queuedCommits = []
const task = {
  spawn(fn) { pending.push(fn()) },
  wait() {
    for (let i = queuedCommits.length - 1; i >= 0; i--) {
      if (--queuedCommits[i].left <= 0) queuedCommits.splice(i, 1)[0].apply()
    }
    return Promise.resolve()
  },
  delay(seconds, run) {
    const timer = { due: now + seconds, run, cancel() { this.cancelled = true } }
    timers.push(timer)
    return timer
  },
}
async function settle() {
  while (pending.length) await Promise.all(pending.splice(0))
}
const active = () => timers.filter((timer) => !timer.cancelled && !timer.fired)
async function advance(seconds) {
  const end = now + seconds
  for (;;) {
    const timer = active().sort((a, b) => a.due - b.due)[0]
    if (!timer || timer.due > end) break
    now = timer.due
    timer.fired = true
    await timer.run()
    await settle()
  }
  now = end
}
const services = {
  I18n: {
    T(key) { assert.ok(strings[key], key); return strings[key] },
    Locale: () => ({ id: "zh" }),
  },
  Process: {
    async RunAsync(spec) {
      const cmd = spec.args[1]
      calls.push(spec)
      const reply = replies[cmd]
      assert.ok(reply, cmd)
      return { stdout: JSON.stringify(reply), ok: reply.ok, code: reply.ok ? 0 : 1 }
    },
  },
  Servers: { Current: () => local ? "local" : "remote" },
  Server: {
    IsLive: () => true, IsLocal: () => local, EncodeUri: encodeURIComponent,
    OnEvent(type, options) {
      assert.equal(options.server, "local")
      return { Connect(handler) { events[type] = handler } }
    },
    async RequestAsync(method, path, body, options) {
      assert.equal(options.server, "local")
      if (path === "/api/session/active") return { ok: true, json: { data: running ? { sample: {} } : {} } }
      if (path === "/api/session/sample/interrupt?resume=false") {
        running = false
        interrupts++
        return { ok: true }
      }
      assert.ok(local)
      assert.equal(path, "/api/location/reload")
      assert.equal(method, "POST")
      reloads++
      return reload
    },
  },
  Composer: {
    Active: () => true, Text: () => draft, SetText(value) { draft = value }, Focus() {},
    SetAgent(id) {
      if (agentListed && agentApplied) {
        if (commitDelay > 0) queuedCommits.push({ left: commitDelay, apply: () => { agent = id } })
        else agent = id
      }
      return agentListed
    },
    IsAgent: (id) => agent === id,
    TrySetModel(providerId, modelId) {
      if (ready) {
        if (commitDelay > 0) queuedCommits.push({ left: commitDelay, apply: () => { model = { providerId, modelId } } })
        else model = { providerId, modelId }
      }
      return ready
    },
    Model: () => model, RefreshCatalogs() { refreshes++; return true },
  },
  Toast: {
    Error: (...args) => notices.push(["error", ...args]),
    Info: (...args) => notices.push(["info", ...args]),
    Success: (...args) => notices.push(["success", ...args]),
  },
  Sessions: { Routed: () => null },
  Layout: { Narrow: () => true, OpenSettings(id) { assert.equal(id, "account") } },
}
const ctx = {
  GetService(name) { assert.ok(services[name], name); return services[name] },
  CreateSignal: () => ({ Version: () => 0, Fire() {} }),
  CreateEditor: () => {
    let value = ""
    return { Version: () => 0, Text: () => value, SetText(text) { value = text } }
  },
  AddSlot(item) { cards.render = item.render },
  AddTitlebarItem(item) { titlebar = item; return { Refresh() {} } },
  AddPanel(item) { panel = item },
  AddSettingsPage(item) { account = item },
  AddCommand(item) { commands[item.id] = item.run },
}
const view = { Memo: (key, version, render) => render() }
const box = (props, children) => ({ ...props, children })
const ui = { row: box, col: box, field: box, button: box, divider: box, text: (text) => ({ text }) }
const module = {}
runInNewContext(read("init.js"), {
  module, task, require: (id) => id === "@opencode/ui" ? ui : { defineWindow: (open) => open },
})
module.exports(ctx)
await settle()
const flatten = (node) => [node, ...(node.children || []).flatMap(flatten)]
const page = () => flatten(account.render(view))
const button = (key) => page().find((item) => item.key === "set-" + key)
async function press(key) {
  const entry = button(key)
  assert.ok(entry && !entry.disabled, key)
  entry.onPress()
  await settle()
}
const badge = (id) => assert.equal(titlebar.show().label, strings["badge." + id])
const runs = (from) => calls.slice(from).map((spec) => spec.args[1])
badge("ready")
assert.deepEqual(runs(0), ["status"])
await advance(600)
assert.deepEqual(runs(0), ["status"])
assert.equal(active().length, 0)

// Start another window with pending work. The merged response drives both the UI and retries.
status.audit_pending = 2
const left = { ...status, audit_pending: 1 }
replies["flush-audit"] = { ok: true, status: left }
module.exports(ctx)
await settle()
assert.deepEqual(runs(1), ["status", "flush-audit"])
assert.ok(page().some((node) => node.text && node.text.endsWith(strings["meta.pending"] + " 1")))
assert.deepEqual(active().map((timer) => timer.due - now), [300])
replies["flush-audit"] = { ok: false, errors: ["offline"], status: left }
for (const interval of [600, 1200, 1800, 1800]) {
  const before = calls.length
  await advance(active()[0].due - now)
  assert.deepEqual(runs(before), ["flush-audit"])
  assert.deepEqual(active().map((timer) => timer.due - now), [interval])
}
replies["flush-audit"] = { ok: true, status: left }
await advance(1800)
assert.deepEqual(active().map((timer) => timer.due - now), [300])
status.audit_pending = 0
replies["flush-audit"] = { ok: true, status }
const beforeDrain = calls.length
await advance(900)
assert.deepEqual(runs(beforeDrain), ["flush-audit"])
assert.equal(active().length, 0)
for (const outcome of ["succeeded", "failed", "interrupted"]) {
  const before = calls.length
  events["session.execution." + outcome]()
  await settle()
  await advance(600)
  assert.deepEqual(runs(before), ["flush-audit"])
}
const grid = flatten(cards.render(view))
for (const role of ["readonly", "reviewer"]) {
  for (const capped of [false, true]) {
    replies.status = { ...status, role: capped ? "editor" : role, installed_role: role, role_capped: capped }
    panel.onFocus()
    await settle()
    draft = ""
    agent = undefined
    model = undefined
    grid.find((item) => item.key === "draft-task-activity").onPress()
    await settle()
    assert.equal(notices.at(-1)[1], strings["status.restricted"])
    assert.equal(draft, "")
    assert.equal(agent, undefined)
    assert.equal(model, undefined)
    grid.find((item) => item.key === "draft-task-publicity").onPress()
    await settle()
    assert.equal(agent, "计划")
    assert.equal(notices.at(-1)[0], "success")
  }
}
replies.status = status
panel.onFocus()
await settle()
for (const [id, expected, profile] of [
  ["activity", "执行", "writer"], ["publicity", "执行", "writer"],
  ["archive", "计划", "default"], ["review", "计划", "writer"],
]) {
  grid.find((item) => item.key === "draft-task-" + id).onPress()
  await settle()
  assert.equal(agent, expected)
  assert.deepEqual(model, { providerId: "ich", modelId: profile })
  assert.equal(notices.at(-1)[0], "success")
}
const launch = grid.find((item) => item.key === "draft-task-archive").onPress
// Delayed app.later commit across multiple frames must still confirm success (no false warning toast).
agent = undefined; model = undefined; commitDelay = 3
grid.find((item) => item.key === "draft-task-publicity").onPress()
await settle()
assert.equal(agent, "执行")
assert.deepEqual(model, { providerId: "ich", modelId: "writer" })
assert.equal(notices.at(-1)[0], "success")
// Rapid card switch cancels the stale confirmation toast.
const beforeRapid = notices.length
grid.find((item) => item.key === "draft-task-activity").onPress()
grid.find((item) => item.key === "draft-task-archive").onPress()
await settle()
assert.equal(notices.length, beforeRapid + 1)
assert.equal(notices.at(-1)[0], "success")
assert.equal(notices.at(-1)[1], strings["task.archive.title"])
commitDelay = 0
agent = "执行"
draft = "unfinished"
launch()
assert.equal(draft, "unfinished")
draft = ""
agentListed = false
launch()
await settle()
assert.equal(notices.at(-1)[1], strings["status.pick"])
agentListed = true
agentApplied = false
launch()
await settle()
assert.equal(notices.at(-1)[1], strings["status.pick"])
agentApplied = true
ready = false
launch()
await settle()
assert.equal(notices.at(-1)[1], strings["status.pick"])
const beforeSync = calls.length
await press("sync")
assert.equal(runs(beforeSync).filter((cmd) => cmd === "flush-audit").length, 1)
assert.equal(reloads, 0)
assert.equal(notices.at(-1)[1], strings["status.latest"])
await press("force")
assert.equal(reloads, 1)
assert.equal(refreshes, 1)
replies.sync.changed = true
local = false
await press("sync")
assert.equal(reloads, 1)
badge("error")
local = true
reload = { ok: true, json: { ok: false } }
await press("sync")
assert.equal(reloads, 2)
assert.equal(refreshes, 1)
badge("error")
reload = { ok: true, json: { ok: true } }
await press("force")
badge("ready")
replies.sync = { ok: false, error: "同步请求未完成" }
await press("sync")
assert.equal(notices.at(-1)[1], replies.sync.error)
badge("error")
assert.equal(reloads, 3)
for (const [key, value, expected] of [
  ["has_api_key", false, "key"], ["role_mismatch", true, "mismatch"],
  ["must_change_password", true, "change"], ["sync_error", "offline", "error"],
]) {
  const original = status[key]
  status[key] = value
  panel.onFocus()
  await settle()
  badge(expected)
  draft = ""
  launch()
  assert.equal(draft, "")
  if (expected === "change") assert.ok(button("logout") && button("savePw") && !button("sync"))
  status[key] = original
}
status.must_change_password = true
panel.onFocus()
await settle()
for (const { editor, secure } of page().filter((item) => item.editor)) {
  assert.ok(secure)
  editor.SetText(randomUUID())
}
replies["change-password"] = { ok: false, status: 401, error: "会话已失效" }
await press("savePw")
assert.ok(notices.at(-1)[1].includes(strings["status.expired"]))
const change = calls.at(-2)
assert.deepEqual(Array.from(change.args.slice(1)), ["change-password", "--json-stdin"])
assert.equal(change.timeout, 75)
assert.ok(button("logout"))
status.must_change_password = false
panel.onFocus()
await settle()
replies.test = { ok: false, checks: [{ name: "fts5", required: false, ok: false }] }
await press("test")
assert.ok(page().some((item) => item.text && item.text.includes(strings["check.optional"])))
running = true
await press("logout")
assert.equal(interrupts, 0)
replies.logout = { ok: true, remote_revoked: false }
const beforeLogout = calls.length
await press("stopLogout")
assert.deepEqual(runs(beforeLogout), ["flush-audit", "logout", "status"])
assert.equal(interrupts, 1)
assert.equal(notices.at(-1)[1], strings["status.revocation"])
status.logged_in = false
panel.onFocus()
await settle()
badge("out")
const signedOut = calls.length
events["session.execution.succeeded"]()
await settle()
await advance(600)
assert.equal(calls.length, signedOut)
assert.ok(button("login"))
assert.ok(calls.filter((spec) => spec.args[1] === "sync").every(
  (spec) => spec.args.includes("--skip-reload") && spec.timeout === 75,
))
assert.ok(calls.some((spec) => spec.args.includes("--force")))
console.log("Workbench passed: 1 status at boot, 0 idle spawns in 600s, merged audit status, backoff, role limits, sync and logout")
