export * as QjIch from "./qj-ich.js"

// [QJ-ICH] Only the local sync client owns this document. Keep the session and
// credential out of plugin events, public config metadata and diagnostics.
import { Option, Schema } from "effect"
import { createHash } from "node:crypto"
import { readFile } from "node:fs/promises"
import os from "node:os"
import path from "node:path"
import type { Info } from "@opencode/schema/config"
import type { ConfigPolicy } from "@opencode/schema/config/policy"

export interface Managed {
  readonly policies: readonly ConfigPolicy.Info[]
  readonly hidden: ReadonlySet<string>
  readonly providers?: Info["providers"]
  readonly hub?: { readonly owner: string; readonly digest: string }
}

export function expand(value: string) {
  return value === "~" || value.startsWith("~/") ? path.join(os.homedir(), value.slice(1)) : value
}

function root() {
  const directory = process.env.QJ_ICH_CONFIG_DIR?.trim()
  return directory
    ? expand(directory)
    : path.join(expand(process.env.XDG_CONFIG_HOME?.trim() || "~/.config"), "qj-ich")
}

const session = Schema.decodeUnknownOption(
  Schema.fromJsonString(
    Schema.Struct({
      hub_url: Schema.String,
      access_token: Schema.String,
      must_change_password: Schema.optional(Schema.Boolean),
      user: Schema.Struct({ username: Schema.String, role: Schema.String }),
    }),
  ),
)
const metadata = Schema.decodeUnknownOption(
  Schema.fromJsonString(
    Schema.Struct({
      hub_url: Schema.String,
      username: Schema.String,
      role: Schema.String,
      role_mismatch: Schema.Boolean,
      api_key_managed: Schema.Boolean,
      api_key_sha256: Schema.String,
      opencode_config_sha256: Schema.String,
      cache_sha256: Schema.String,
    }),
  ),
)

export function digest(value: string) {
  return createHash("sha256").update(value).digest("hex")
}

export async function account() {
  const value = Option.getOrUndefined(session(await readFile(path.join(root(), "session.json"), "utf8").catch(() => "")))
  if (!value?.access_token || !value.hub_url || !value.user.username.trim()) return
  return {
    owner: digest(value.hub_url.replace(/\/+$/, "") + "\n" + value.user.username.trim().toLowerCase()).slice(0, 16),
    username: value.user.username,
    role: value.user.role,
    hub: value.hub_url,
    restricted: value.must_change_password,
  }
}

// bootstrap_meta is committed last. A half-written sync, stale account or
// unmatched key must never fall back to a saved integration credential.
export async function bootstrap() {
  const [user, text, key] = await Promise.all([
    account(),
    readFile(path.join(root(), "bootstrap_meta.json"), "utf8").catch(() => ""),
    readFile(path.join(root(), "api_key.txt"), "utf8").catch(() => ""),
  ])
  const meta = Option.getOrUndefined(metadata(text))
  if (!meta?.api_key_managed || meta.role_mismatch || !user || user.restricted || !key.trim()) return
  if (user.username !== meta.username || user.hub !== meta.hub_url || user.role !== meta.role) return
  if (meta.api_key_sha256 !== digest(key)) return
  return { owner: user.owner, digest: digest(key.trim()), meta }
}

export function cache(file: string) {
  const normal = path.join(root(), "opencode.json")
  return path.resolve(normal) === path.resolve(file) ? path.join(root(), "bootstrap_config.json") : normal
}
