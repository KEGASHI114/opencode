export * as QjIchAuditPlugin from "./qj-ich-audit.js"

// [QJ-ICH] Opt-in, strictly metadata-only audit spooler.
// Activated only when `QJ_ICH_AUDIT_ENABLED=1`. Never records prompts, responses,
// tool arguments, tool outputs, file paths/resources, or error message bodies.

import { QjIch } from "../config/qj-ich.js"
import { define } from "@opencode/plugin/effect/plugin"
import { Effect, Stream } from "effect"
import crypto from "node:crypto"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"

interface AuditMetadataRecord {
  readonly event_id: string
  readonly ts: string
  readonly event_type: string
  readonly session_id?: string
  readonly agent?: string
  readonly tool?: string
  readonly status: string
  readonly duration_ms?: number
  readonly device_id: string
}

const MAX_INFLIGHT = 2000

function safeString(value: unknown, maxLen = 128): string | undefined {
  if (typeof value !== "string") return undefined
  const clean = value.replace(/[\r\n]+/g, " ").trim()
  return clean ? clean.slice(0, maxLen) : undefined
}

function resolveSpoolPath() {
  const explicit = process.env.QJ_ICH_AUDIT_SPOOL
  if (explicit) return QjIch.expand(explicit)
  const data = process.env.QJ_ICH_DATA_DIR
  const directory = data ? QjIch.expand(data) : path.join(QjIch.expand(process.env.XDG_DATA_HOME || "~/.local/share"), "qj-ich")
  return path.join(directory, "audit_spool.jsonl")
}

let nextWarning = 0
function warn(held = false) {
  if (Date.now() < nextWarning) return
  nextWarning = Date.now() + 60_000
  console.warn(held
    ? "[QJ-ICH] Audit completion isolated after account change. Review the held spool."
    : "[QJ-ICH] Audit spool write failed. Check directory permissions and disk space.")
}

function owner() {
  return QjIch.account().then((user) => user?.owner ?? "unattributed")
}

function emit(record: Omit<AuditMetadataRecord, "event_id" | "ts" | "device_id">, started?: Promise<string>) {
  if (process.env.QJ_ICH_AUDIT_ENABLED !== "1") return
  const ts = new Date().toISOString()
  // Batch 1 retains event_id, but drops unrecognized fields. Bind the pseudonymous
  // owner here and isolate late completions instead of attributing them to the next user.
  void Promise.all([started, owner()]).then(async ([original, current]) => {
    const spool = resolveSpoolPath()
    const file = original && original !== current ? spool + "." + original + ".held" : spool
    const payload: AuditMetadataRecord = {
      event_id: (original ?? current) + "-" + crypto.randomUUID(),
      ts,
      device_id: QjIch.digest(os.hostname()).slice(0, 16),
      ...record,
    }
    await fs.promises.mkdir(path.dirname(file), { recursive: true, mode: 0o700 })
    await fs.promises.appendFile(file, JSON.stringify(payload) + "\n", { mode: 0o600 })
    if (file !== spool) warn(true)
  }).catch(() => warn())
}

export function denied(input: { sessionID: string; agent?: string; action: string }) {
  emit({
    event_type: "permission.denied",
    session_id: safeString(input.sessionID),
    agent: safeString(input.agent, 64),
    tool: safeString(input.action),
    status: "denied",
  })
}

export const Plugin = define({
  id: "qj-ich.audit",
  effect: Effect.fn(function* (ctx) {
    if (process.env.QJ_ICH_AUDIT_ENABLED !== "1") return

    const executions = new Map<string, Promise<string>>()
    const callStarts = new Map<string, { time: number; owner: Promise<string> }>()

    yield* ctx.tool.hook("execute.before", (event) =>
      Effect.sync(() => {
        if (callStarts.size >= MAX_INFLIGHT) {
          const oldest = callStarts.keys().next().value
          if (oldest !== undefined) callStarts.delete(oldest)
        }
        callStarts.set(String(event.id), { time: Date.now(), owner: executions.get(event.sessionID) ?? owner() })
      }),
    )

    yield* ctx.tool.hook("execute.after", (event) =>
      Effect.sync(() => {
        const key = String(event.id)
        const started = callStarts.get(key)
        callStarts.delete(key)
        const duration = started !== undefined ? Math.max(0, Date.now() - started.time) : undefined
        emit({
          event_type: "tool.call",
          session_id: safeString(event.sessionID),
          agent: safeString(event.agent, 64),
          tool: safeString(event.tool),
          status: event.status === "completed" ? "ok" : "error",
          ...(duration !== undefined ? { duration_ms: duration } : {}),
        }, started?.owner)
      }),
    )

    yield* ctx.event
      .subscribe({
        types: [
          "session.execution.started",
          "session.execution.succeeded",
          "session.execution.failed",
          "session.execution.interrupted",
        ],
      })
      .pipe(
        Stream.runForEach((event) =>
          Effect.sync(() => {
            const sessionID = event.data.sessionID
            if (event.type === "session.execution.started") {
              executions.set(sessionID, owner())
              return
            }
            const started = executions.get(sessionID)
            executions.delete(sessionID)
            const status =
              event.type === "session.execution.succeeded"
                ? "ok"
                : event.type === "session.execution.interrupted"
                  ? "interrupted"
                  : "error"
            emit({
              event_type: "session.execution",
              session_id: safeString(sessionID),
              status,
            }, started)
          }),
        ),
        Effect.ignore,
        Effect.forkScoped({ startImmediately: true }),
      )
  }),
})
