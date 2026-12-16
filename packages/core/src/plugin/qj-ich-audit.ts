export * as QjIchAuditPlugin from "./qj-ich-audit.js"

// [QJ-ICH] Opt-in, strictly metadata-only audit spooler.
// Activated only when `QJ_ICH_AUDIT_ENABLED=1`. Never records prompts, responses,
// tool arguments, tool outputs, file paths/resources, or error message bodies.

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

function resolveSpoolPath(): string {
  const explicit = process.env.QJ_ICH_AUDIT_SPOOL?.trim()
  if (explicit) return explicit
  const xdg = process.env.XDG_DATA_HOME?.trim()
  if (xdg) return path.join(xdg, "qj-ich", "audit_spool.jsonl")
  return path.join(os.homedir(), ".local", "share", "qj-ich", "audit_spool.jsonl")
}

export const Plugin = define({
  id: "qj-ich.audit",
  effect: Effect.fn(function* (ctx) {
    if (process.env.QJ_ICH_AUDIT_ENABLED !== "1") return

    const spoolPath = resolveSpoolPath()
    const deviceId = crypto.createHash("sha256").update(os.hostname()).digest("hex").slice(0, 16)
    const callStarts = new Map<string, number>()

    try {
      fs.mkdirSync(path.dirname(spoolPath), { recursive: true, mode: 0o700 })
    } catch {
      // Best-effort: never fail server startup if spool dir cannot be created.
    }

    const emit = (record: Omit<AuditMetadataRecord, "event_id" | "ts" | "device_id">) => {
      const payload: AuditMetadataRecord = {
        event_id: crypto.randomUUID(),
        ts: new Date().toISOString(),
        device_id: deviceId,
        ...record,
      }
      fs.appendFile(spoolPath, `${JSON.stringify(payload)}\n`, { encoding: "utf8", mode: 0o600 }, () => {})
    }

    yield* ctx.tool.hook("execute.before", (event) =>
      Effect.sync(() => {
        if (callStarts.size >= MAX_INFLIGHT) {
          const oldest = callStarts.keys().next().value
          if (oldest !== undefined) callStarts.delete(oldest)
        }
        callStarts.set(String(event.id), Date.now())
      }),
    )

    yield* ctx.tool.hook("execute.after", (event) =>
      Effect.sync(() => {
        const key = String(event.id)
        const started = callStarts.get(key)
        callStarts.delete(key)
        const duration = started !== undefined ? Math.max(0, Date.now() - started) : undefined
        emit({
          event_type: "tool.call",
          session_id: safeString(event.sessionID),
          agent: safeString(event.agent, 64),
          tool: safeString(event.tool),
          status: event.status === "completed" ? "ok" : "error",
          ...(duration !== undefined ? { duration_ms: duration } : {}),
        })
      }),
    )

    yield* ctx.permission.hook("evaluate", (event) =>
      Effect.sync(() => {
        if (event.effect !== "deny") return
        emit({
          event_type: "permission.denied",
          session_id: safeString(event.sessionID),
          agent: safeString(event.agent, 64),
          tool: safeString(event.action),
          status: "denied",
        })
      }),
    )

    yield* ctx.event
      .subscribe({
        types: ["session.execution.succeeded", "session.execution.failed", "session.execution.interrupted"],
      })
      .pipe(
        Stream.runForEach((event) =>
          Effect.sync(() => {
            const status =
              event.type === "session.execution.succeeded"
                ? "ok"
                : event.type === "session.execution.interrupted"
                  ? "interrupted"
                  : "error"
            emit({
              event_type: "session.execution",
              session_id: safeString(event.data.sessionID),
              status,
            })
          }),
        ),
        Effect.ignore,
        Effect.forkScoped({ startImmediately: true }),
      )
  }),
})
