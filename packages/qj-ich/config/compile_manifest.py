#!/usr/bin/env python3
"""Compile a model-agnostic qj-ich models-manifest.json and role policy into OpenCode v2 config.

Keeps standard library dependencies only so it can run on any host (Windows build PC,
KylinOS client, or qj-ich-hub backend) without installing extra Python packages.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import re
import sys
from urllib.parse import urlsplit
from pathlib import Path
from typing import Any

REQUIRED_PROFILES = ("default", "vision", "writer", "fast")
ALIAS_PROVIDER_ID = "ich"
PROVIDER_EXTRA_KEYS = frozenset({"privacy_tier"})
MODEL_EXTRA_KEYS = frozenset({"privacy_tier", "notes"})

PROFILE_LABELS = {
    "default": "默认档位",
    "vision": "识图档位（私有）",
    "writer": "撰稿档位",
    "fast": "快速档位",
}

# OpenCode v2 registers markdown agents under their frontmatter `name` field when present.
DEFAULT_AGENT_BY_ROLE = {
    "editor": "活动材料专员",
    "reviewer": "材料校对员",
    "readonly": "名录台账助手",
    "admin": "活动材料专员",
}


def default_agent_for_role(role: str | None) -> str:
    """Return the recommended default primary agent ID for a given RBAC role."""
    if not role:
        return "活动材料专员"
    return DEFAULT_AGENT_BY_ROLE.get(role.strip().lower(), "活动材料专员")


def build_mcp_servers(
    *,
    python_bin: str = "python3",
    docx_server: str | None = None,
    default_template: str | None = None,
    allowed_roots: str | None = None,
    archive_server: str | None = None,
    catalog_db: str | None = None,
    search_server: str | None = None,
    search_provider: str = "duckduckgo",
    searxng_url: str | None = None,
) -> dict[str, Any]:
    """Build OpenCode v2 local stdio MCP server definitions for qj-ich."""
    mcp_servers: dict[str, Any] = {}
    if docx_server:
        env_map: dict[str, str] = {}
        if default_template:
            env_map["QJ_ICH_DEFAULT_TEMPLATE"] = default_template
        if allowed_roots:
            env_map["QJ_ICH_ALLOWED_ROOTS"] = allowed_roots
        mcp_servers["qj-ich-docx"] = {
            "type": "local",
            "command": [python_bin, docx_server],
            "protocol": "legacy",
            "codemode": False,
            **({"environment": env_map} if env_map else {}),
        }
    if archive_server:
        env_map = {}
        if catalog_db:
            env_map["QJ_ICH_CATALOG_DB"] = catalog_db
        mcp_servers["qj-ich-archive"] = {
            "type": "local",
            "command": [python_bin, archive_server],
            "protocol": "legacy",
            "codemode": False,
            **({"environment": env_map} if env_map else {}),
        }
    if search_server:
        env_map = {}
        if search_provider:
            env_map["QJ_ICH_SEARCH_PROVIDER"] = search_provider
        if searxng_url:
            env_map["QJ_ICH_SEARXNG_URL"] = searxng_url
        mcp_servers["qj-ich-search"] = {
            "type": "local",
            "command": [python_bin, search_server],
            "protocol": "legacy",
            "codemode": False,
            **({"environment": env_map} if env_map else {}),
        }
    return mcp_servers


class ManifestError(ValueError):
    """Raised when a models-manifest or role policy document is invalid."""


def _parse_model_ref(ref: str) -> tuple[str, str]:
    if not isinstance(ref, str) or "/" not in ref:
        raise ManifestError(f"Invalid model reference {ref!r}: expected '<provider>/<model>'")
    provider_id, model_id = ref.split("/", 1)
    if not provider_id or not model_id or "#" in provider_id or "#" in model_id:
        raise ManifestError(f"Invalid model reference {ref!r}: expected '<provider>/<model>'")
    if provider_id == ALIAS_PROVIDER_ID:
        raise ManifestError(f"Profile target {ref!r} cannot reference virtual alias provider '{ALIAS_PROVIDER_ID}'")
    return provider_id, model_id


def _clean_provider(raw: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for k, v in raw.items():
        if k in PROVIDER_EXTRA_KEYS:
            continue
        if k == "models" and isinstance(v, dict):
            cleaned["models"] = {
                mid: {mk: copy.deepcopy(mv) for mk, mv in mcfg.items() if mk not in MODEL_EXTRA_KEYS}
                for mid, mcfg in v.items()
                if isinstance(mcfg, dict)
            }
        else:
            cleaned[k] = copy.deepcopy(v)
    return cleaned


POLICY_ACTIONS = frozenset({
    "provider.use", "tool.use", "experimental.tool.auto", "experimental.permission.save",
    "experimental.server.pair", "integration.connect", "integration.use", "mcp.use",
    "skill.use", "plugin.use", "websearch.use",
})
MODES = ("full", "system", "user")
USER_KEYS = ("providers", "model", "default_agent")
_REFERENCE = re.compile(r"\{(?:env:[A-Za-z_][A-Za-z0-9_]*|file:[^{}\r\n]+)\}")


def validate_policy(policy: dict[str, Any]) -> None:
    if not isinstance(policy, dict) or not isinstance(policy.get("policies"), list):
        raise ManifestError("Expected a policy object with a policies array")
    if "role" in policy and (not isinstance(policy["role"], str) or policy["role"] not in DEFAULT_AGENT_BY_ROLE):
        raise ManifestError("Invalid role")
    for key in ("allow_custom_provider", "hide_dev_agents"):
        if key in policy and not isinstance(policy[key], bool):
            raise ManifestError(f"{key} must be boolean")
    for row in policy["policies"]:
        if (not isinstance(row, dict) or set(row) != {"action", "resource", "effect"}
                or not isinstance(row["action"], str) or row["action"] not in POLICY_ACTIONS
                or not isinstance(row["resource"], str) or not row["resource"].strip()
                or row["effect"] not in ("allow", "deny")):
            raise ManifestError("Invalid policy statement (action, resource, effect)")


def _credential(key: str) -> bool:
    name = re.sub("[^a-z0-9]", "", key.lower())
    return name.endswith(("apikey", "authorization", "token", "accesskey", "passphrase",
                          "password", "secret", "credential", "privatekey", "cookie", "subscriptionkey")) or name in (
        "key", "token", "auth", "xauth", "xkey", "bearer", "credentials",
    )


def public_manifest(value: Any, *, validate: bool = False, keep_references: bool = False) -> Any:
    """Validate references before publishing. Drop credential fields from bootstrap metadata."""
    if isinstance(value, list):
        return [public_manifest(item, validate=validate, keep_references=keep_references) for item in value]
    if not isinstance(value, dict):
        if validate and isinstance(value, float) and not math.isfinite(value):
            raise ManifestError("Non-finite JSON number")
        return value
    clean = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise ManifestError("Manifest object keys must be strings")
        if _credential(key):
            if isinstance(item, str) and _REFERENCE.fullmatch(item):
                if keep_references:
                    clean[key] = item
            elif validate:
                raise ManifestError("Credentials must be {file:...} or {env:...} references")
            continue
        if key == "headers" and not (validate or keep_references):
            continue
        clean[key] = public_manifest(item, validate=validate, keep_references=keep_references)
    return clean


def _validate_cost(cost: Any) -> None:
    # packages/schema/src/config/provider.ts accepts a single rate or a list of tiers.
    for rate in cost if isinstance(cost, list) else [cost]:
        if not isinstance(rate, dict) or any(type(rate.get(k)) not in (int, float) for k in ("input", "output")):
            raise ManifestError("Invalid model cost")
        tier = rate.get("tier", {"type": "context", "size": 0})
        if not isinstance(tier, dict) or tier.get("type") != "context" or type(tier.get("size")) is not int:
            raise ManifestError("Invalid model cost tier")
        cache = rate.get("cache", {})
        if not isinstance(cache, dict) or any(type(cache.get(k, 0)) not in (int, float) for k in ("read", "write")):
            raise ManifestError("Invalid cache cost")


def _validate_headers(headers: Any) -> None:
    if not isinstance(headers, dict):
        raise ManifestError("headers must be an object")
    for key, header in headers.items():
        if (not re.fullmatch(r"[!#$%&'*+\-.^_~\x60|0-9A-Za-z]+", key)
                or not isinstance(header, str) or "\n" in header or "\r" in header):
            raise ManifestError("Invalid header")


def _validate_settings(settings: dict[str, Any]) -> None:
    if "headers" in settings:
        _validate_headers(settings["headers"])
    compaction = settings.get("compaction", {"type": "summary"})
    if not isinstance(compaction, dict) or compaction.get("type") not in ("summary", "native"):
        raise ManifestError("Invalid compaction setting")
    if "tls" in settings:
        tls = settings["tls"]
        if not isinstance(tls, dict) or not isinstance(tls.get("cert"), str) or not isinstance(tls.get("key"), str):
            raise ManifestError("Invalid TLS settings")
    cache = settings.get("cache", {})
    if not isinstance(cache, dict):
        raise ManifestError("Invalid cache settings")
    ttl = cache.get("ttl", "0s")
    if not isinstance(ttl, str) or not re.fullmatch(r"[0-9]+(?:ms|s|m|h|d)", ttl):
        raise ManifestError("Invalid cache TTL")
    warming = cache.get("warming", False)
    if not isinstance(warming, bool) and (not isinstance(warming, dict)
            or any(not isinstance(warming.get(k, ""), str) for k in ("interval", "duration"))):
        raise ManifestError("Invalid cache warming settings")


def _validate_entry(entry: Any) -> None:
    if not isinstance(entry, dict):
        raise ManifestError("Every provider, model and variant must be an object")
    for field in ("settings", "compatibility", "body", "limit", "capabilities"):
        if field in entry and not isinstance(entry[field], dict):
            raise ManifestError(f"{field} must be an object")
    for field in ("modelID", "package", "name", "family", "canonical", "type", "identity"):
        if field in entry and not isinstance(entry[field], str):
            raise ManifestError(f"{field} must be a string")
    if "cost" in entry:
        _validate_cost(entry["cost"])
    if "releaseDate" in entry and (not isinstance(entry["releaseDate"], str)
                                   or not re.fullmatch(r"[0-9]{4}-[0-9]{2}(?:-[0-9]{2})?", entry["releaseDate"])):
        raise ManifestError("Invalid model releaseDate")
    if "realtime" in entry:
        realtime = entry["realtime"]
        if (not isinstance(realtime, dict) or not isinstance(realtime.get("protocol"), str)
                or realtime.get("auth", "none") not in ("ephemeral", "none", "direct")
                or not isinstance(realtime.get("transports", []), list)
                or any(x not in ("webrtc", "websocket") for x in realtime.get("transports", []))):
            raise ManifestError("Invalid realtime settings")
    if entry.get("privacy_tier", "public") not in ("private", "public"):
        raise ManifestError("Invalid privacy_tier")
    _validate_headers(entry.get("headers", {}))
    settings = entry.get("settings", {})
    _validate_settings(settings)
    if "baseURL" in settings:
        url = settings["baseURL"]
        if not isinstance(url, str) or re.search(r"[\s\\]", url):
            raise ManifestError("Invalid baseURL")
        try:
            parsed = urlsplit(url)
            if (parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None
                    or parsed.query or parsed.fragment or parsed.port == 0):
                raise ManifestError("Invalid baseURL")
        except ValueError:
            raise ManifestError("Invalid baseURL") from None
    for key in ("timeout", "headerTimeout", "chunkTimeout"):
        if key in settings and settings[key] is not False and type(settings[key]) not in (int, float):
            raise ManifestError(f"Invalid {key}")
    if any(type(v) is not int for v in entry.get("limit", {}).values()):
        raise ManifestError("Invalid model limit")
    caps = entry.get("capabilities", {})
    compat = entry.get("compatibility", {})
    for obj, props in (
        (entry, ("disabled",)),
        (caps, ("tools", "temperature")),
        (compat, ("requireReasoning", "requireFinishReason", "requireAssistantAfterTool", "supportsPromptCacheKey",
                  "streamUsage", "requireSignature", "supportsThinkingBlockBinding", "supportsEffortUpdates", "supportsSystemUpdates")),
    ):
        for key in props:
            if key in obj and not isinstance(obj[key], bool):
                raise ManifestError(f"{key} must be boolean")
    reasoning = caps.get("reasoning", {"supported": False})
    if (not isinstance(reasoning, dict) or not isinstance(reasoning.get("supported"), bool)
            or not isinstance(reasoning.get("toggle", False), bool)):
        raise ManifestError("Invalid capabilities.reasoning")
    budget = reasoning.get("budget", {})
    if not isinstance(budget, dict) or any(type(budget.get(k, 0)) is not int for k in ("min", "max")):
        raise ManifestError("Invalid reasoning budget")
    freeform = caps.get("freeform", [])
    if not isinstance(freeform, list) or any(x not in ("text", "regex", "lark") for x in freeform):
        raise ManifestError("Invalid capabilities.freeform")
    for obj, key in ((entry, "env"), (caps, "input"), (caps, "output"), (reasoning, "effort")):
        if key in obj and (not isinstance(obj[key], list) or any(not isinstance(s, str) for s in obj[key])):
            raise ManifestError(f"{key} must be a string array")
    for obj, key, choices in (
        (settings, "transport", ("http", "websocket")),
        (settings, "encoding", ("zstd", "gzip", "none")),
        (compat, "mediaInput", ("assets", "state", "root")),
        (compat, "cacheFormat", ("anthropic", "alibaba")),
        (compat, "maxTokensField", ("max_completion_tokens", "max_tokens")),
    ):
        if key in obj and obj[key] not in choices:
            raise ManifestError(f"Invalid {key}")
    if not isinstance(compat.get("reasoningField", ""), str):
        raise ManifestError("Invalid reasoningField")
    if not isinstance(entry.get("variants", []), list):
        raise ManifestError("variants must be an array")
    for variant in entry.get("variants", []):
        _validate_entry(variant)
        if not isinstance(variant.get("id"), str) or not variant["id"]:
            raise ManifestError("Missing variant id")


def validate_manifest(
    manifest: dict[str, Any],
    *,
    allow_public_vision: bool = False,
) -> dict[str, tuple[str, str]]:
    """Validate manifest structure and return parsed profile -> (provider_id, model_id) mapping."""
    if not isinstance(manifest, dict):
        raise ManifestError("Manifest root must be a JSON object")

    providers = manifest.get("providers")
    if not isinstance(providers, dict) or not providers:
        raise ManifestError("Manifest 'providers' must be a non-empty object")
    if ALIAS_PROVIDER_ID in providers:
        raise ManifestError(f"Manifest 'providers' must not define reserved provider id '{ALIAS_PROVIDER_ID}'")

    public_manifest(manifest, validate=True)
    for pid, provider in providers.items():
        if not isinstance(pid, str) or not re.fullmatch(r"[^/#*?\s]+", pid):
            raise ManifestError("Invalid provider id")
        _validate_entry(provider)
        models = provider.get("models")
        if not isinstance(models, dict):
            raise ManifestError("Provider models must be an object")
        for model in models.values():
            _validate_entry(model)

    profiles = manifest.get("profiles")
    if not isinstance(profiles, dict):
        raise ManifestError("Manifest 'profiles' must be an object")

    missing = [name for name in REQUIRED_PROFILES if name not in profiles]
    if missing:
        raise ManifestError(f"Manifest 'profiles' missing required keys: {', '.join(missing)}")

    resolved: dict[str, tuple[str, str]] = {}
    for profile_name, ref in profiles.items():
        provider_id, model_id = _parse_model_ref(ref)
        if provider_id not in providers:
            raise ManifestError(f"Profile '{profile_name}' references unknown provider '{provider_id}'")
        p_cfg = providers[provider_id]
        models = p_cfg["models"]
        if model_id not in models:
            raise ManifestError(
                f"Profile '{profile_name}' references unknown model '{model_id}' in provider '{provider_id}'"
            )
        # The legacy allow_public_vision flag cannot relax private document handling.
        if profile_name in ("default", "writer", "vision"):
            model = models[model_id]
            base = p_cfg.get("settings", {}).get("baseURL")
            for layer in [p_cfg, model] + model.get("variants", []):
                if layer.get("privacy_tier", p_cfg.get("privacy_tier")) != "private":
                    raise ManifestError(f"Profile '{profile_name}' requires privacy_tier=private")
                if not base or layer.get("settings", {}).get("baseURL", base) != base:
                    raise ManifestError(f"Profile '{profile_name}' must use the private provider baseURL")
        resolved[profile_name] = (provider_id, model_id)
    return resolved


def _build_alias_model(
    profile_name: str,
    target_provider_id: str,
    target_model_id: str,
    target_provider: dict[str, Any],
    target_model: dict[str, Any],
) -> dict[str, Any]:
    """Create a self-contained model entry under virtual provider `ich` referencing any provider/model."""
    merged_settings = copy.deepcopy(target_provider.get("settings") or {})
    if isinstance(target_model.get("settings"), dict):
        merged_settings.update(copy.deepcopy(target_model["settings"]))

    merged_headers = copy.deepcopy(target_provider.get("headers") or {})
    if isinstance(target_model.get("headers"), dict):
        merged_headers.update(copy.deepcopy(target_model["headers"]))

    merged_compat = copy.deepcopy(target_provider.get("compatibility") or {})
    if isinstance(target_model.get("compatibility"), dict):
        merged_compat.update(copy.deepcopy(target_model["compatibility"]))

    entry: dict[str, Any] = {
        "modelID": target_model.get("modelID") or target_model_id,
        "name": PROFILE_LABELS.get(profile_name, profile_name),
    }
    pkg = target_model.get("package") or target_provider.get("package")
    if pkg:
        entry["package"] = pkg
    if merged_settings:
        entry["settings"] = merged_settings
    if merged_headers:
        entry["headers"] = merged_headers
    if merged_compat:
        entry["compatibility"] = merged_compat
    for passthrough in ("capabilities", "limit", "body", "variants", "cost", "family", "type"):
        if passthrough in target_model and target_model[passthrough] is not None:
            entry[passthrough] = copy.deepcopy(target_model[passthrough])
    return entry


def compile_opencode_config(
    manifest: dict[str, Any],
    *,
    role_policy: dict[str, Any] | None = None,
    base_url_overrides: dict[str, str] | None = None,
    api_key_overrides: dict[str, str] | None = None,
    default_agent: str | None = None,
    mode: str = "full",
    instructions: list[str] | None = None,
    skills: list[str] | None = None,
    mcp_servers: dict[str, Any] | None = None,
    allow_public_vision: bool = False,
) -> dict[str, Any]:
    """Compile a validated manifest + optional role policy into an OpenCode v2 opencode.json dict."""
    if mode not in MODES:
        raise ManifestError("Expected full, system or user mode")
    if role_policy is not None:
        validate_policy(role_policy)
    role = (role_policy or {}).get("role")
    if base_url_overrides or api_key_overrides:
        validate_manifest(manifest)
    working = copy.deepcopy(manifest)
    if base_url_overrides:
        for pid, url in base_url_overrides.items():
            if pid in working.get("providers", {}):
                working["providers"][pid].setdefault("settings", {})["baseURL"] = url
    if api_key_overrides:
        for pid, key in api_key_overrides.items():
            if pid in working.get("providers", {}):
                working["providers"][pid].setdefault("settings", {})["apiKey"] = key

    resolved_profiles = validate_manifest(working, allow_public_vision=allow_public_vision)

    providers_out: dict[str, Any] = {}
    for pid, pcfg in working["providers"].items():
        providers_out[pid] = _clean_provider(pcfg)

    alias_models: dict[str, Any] = {}
    for profile_name, (pid, mid) in resolved_profiles.items():
        alias_models[profile_name] = _build_alias_model(
            profile_name,
            pid,
            mid,
            providers_out[pid],
            providers_out[pid]["models"][mid],
        )

    alias_settings: dict[str, Any] = {}
    default_pid = resolved_profiles["default"][0]
    default_settings = providers_out[default_pid].get("settings") or {}
    for key in ("timeout", "headerTimeout", "chunkTimeout"):
        vals = [
            providers_out[pid]["settings"][key]
            for pid, _ in resolved_profiles.values()
            if type(providers_out[pid].get("settings", {}).get(key)) in (int, float)
        ]
        if vals:
            alias_settings[key] = max(vals)
        elif key in default_settings:
            alias_settings[key] = copy.deepcopy(default_settings[key])

    providers_out[ALIAS_PROVIDER_ID] = {
        "name": "馆内模型档位",
        **({"settings": alias_settings} if alias_settings else {}),
        "models": alias_models,
    }

    config: dict[str, Any] = {
        "update": "disable",
        "share": "disabled",
        "default_agent": default_agent or default_agent_for_role(role),
        "model": f"{ALIAS_PROVIDER_ID}/default",
        "providers": providers_out,
    }

    if instructions:
        config["instructions"] = list(instructions)
    if skills:
        config["skills"] = list(skills)
    if mcp_servers:
        config["mcp"] = {"servers": copy.deepcopy(mcp_servers)}
        if role in ("reviewer", "readonly") and "qj-ich-docx" in mcp_servers:
            config["mcp"]["servers"]["qj-ich-docx"].setdefault("environment", {})["QJ_ICH_DOCX_READONLY"] = "1"

    if role_policy is not None:
        policies = copy.deepcopy(role_policy.get("policies") or [])
        allow_custom = bool(role_policy.get("allow_custom_provider", False))
        if not allow_custom:
            # Append allow rules AFTER `deny *` inside the same managed document because
            # OpenCode's ManagedPolicy.match picks the last matching statement.
            allowed_ids = sorted(providers_out.keys())
            for pid in allowed_ids:
                policies.append({"action": "provider.use", "resource": pid, "effect": "allow"})
                policies.append({"action": "integration.use", "resource": pid, "effect": "allow"})
        if policies:
            config["policies"] = policies
        if role_policy.get("hide_dev_agents"):
            config["agents"] = {"build": {"hidden": True}, "plan": {"hidden": True}}

    if mode == "user":
        return {key: config[key] for key in USER_KEYS}
    if mode == "system":
        return {key: value for key, value in config.items() if key not in USER_KEYS}

    return config


def _parse_kv_list(items: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ManifestError(f"Expected KEY=VALUE override, got {item!r}")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile qj-ich models-manifest.json into OpenCode v2 opencode.json")
    parser.add_argument("--manifest", required=True, help="Path to models-manifest.json")
    parser.add_argument("--policy", help="Optional path to policies.<role>.json")
    parser.add_argument("--output", help="Output path for opencode.json (prints to stdout if omitted)")
    parser.add_argument("--role", choices=DEFAULT_AGENT_BY_ROLE)
    parser.add_argument("--mode", choices=MODES, default="full")
    parser.add_argument("--default-agent", help="Default primary agent ID")
    parser.add_argument("--instruction", action="append", default=[], help="Instruction file path (repeatable)")
    parser.add_argument("--skill-dir", action="append", default=[], help="Skill directory path (repeatable)")
    parser.add_argument("--docx-server", help="Path to mcp/docx-tools/server.py")
    parser.add_argument("--archive-server", help="Path to mcp/archive-search/server.py")
    parser.add_argument("--catalog-db", help="Path to SQLite catalog.db passed to QJ_ICH_CATALOG_DB")
    parser.add_argument("--search-server", help="Path to mcp/web-search/server.py")
    parser.add_argument(
        "--search-provider",
        default="duckduckgo",
        choices=("duckduckgo", "searxng", "disabled"),
        help="Outbound search backend passed to QJ_ICH_SEARCH_PROVIDER",
    )
    parser.add_argument("--searxng-url", help="Optional SearXNG base URL passed to QJ_ICH_SEARXNG_URL")
    parser.add_argument("--python-bin", default="python3", help="Python interpreter for local MCP servers")
    parser.add_argument("--default-template", help="Default DOCX template path passed to QJ_ICH_DEFAULT_TEMPLATE")
    parser.add_argument("--allowed-roots", help="Optional allowed root dirs passed to QJ_ICH_ALLOWED_ROOTS")
    parser.add_argument("--base-url", action="append", default=[], help="Override provider baseURL (provider=url)")
    parser.add_argument("--api-key", action="append", default=[], help="Override provider apiKey (provider=value)")
    parser.add_argument("--allow-public-vision", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--check", action="store_true", help="Validate only; do not emit output")
    args = parser.parse_args(argv)

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    policy_path = args.policy
    if args.role and not policy_path:
        policy_path = Path(__file__).resolve().parents[1] / "defaults" / f"policies.{args.role}.json"
    role_policy = json.loads(Path(policy_path).read_text(encoding="utf-8")) if policy_path else None
    if role_policy is not None:
        validate_policy(role_policy)
        if args.role and role_policy.get("role", args.role) != args.role:
            parser.error("--role does not match --policy")
        if args.role:
            role_policy["role"] = args.role

    mcp_servers = build_mcp_servers(
        python_bin=args.python_bin,
        docx_server=args.docx_server,
        default_template=args.default_template,
        allowed_roots=args.allowed_roots,
        archive_server=args.archive_server,
        catalog_db=args.catalog_db,
        search_server=args.search_server,
        search_provider=args.search_provider,
        searxng_url=args.searxng_url,
    )

    compiled = compile_opencode_config(
        manifest,
        role_policy=role_policy,
        mode=args.mode,
        base_url_overrides=_parse_kv_list(args.base_url),
        api_key_overrides=_parse_kv_list(args.api_key),
        default_agent=args.default_agent,
        instructions=args.instruction or None,
        skills=args.skill_dir or None,
        mcp_servers=mcp_servers or None,
        allow_public_vision=args.allow_public_vision,
    )

    if args.check:
        print(f"OK: {args.mode}")
        return 0

    rendered = json.dumps(compiled, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(rendered)
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
