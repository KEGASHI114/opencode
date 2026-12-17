#!/usr/bin/env python3
"""Compile a model-agnostic qj-ich models-manifest.json and role policy into OpenCode v2 config.

Keeps standard library dependencies only so it can run on any host (Windows build PC,
KylinOS client, or qj-ich-hub backend) without installing extra Python packages.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

REQUIRED_PROFILES = ("default", "vision", "writer", "fast")
ALIAS_PROVIDER_ID = "ich"
PROVIDER_EXTRA_KEYS = frozenset({"privacy_tier"})
MODEL_EXTRA_KEYS = frozenset({"privacy_tier", "notes"})

PROFILE_LABELS = {
    "default": "ICH Default Profile",
    "vision": "ICH Vision Profile (Private)",
    "writer": "ICH Writer Profile",
    "fast": "ICH Fast Profile",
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
        models = p_cfg.get("models") if isinstance(p_cfg, dict) else None
        if not isinstance(models, dict) or model_id not in models:
            raise ManifestError(
                f"Profile '{profile_name}' references unknown model '{model_id}' in provider '{provider_id}'"
            )
        if profile_name == "vision" and not allow_public_vision:
            tier = p_cfg.get("privacy_tier", "public")
            if tier != "private":
                raise ManifestError(
                    f"Profile 'vision' points to provider '{provider_id}' with privacy_tier={tier!r}; "
                    "expected 'private' so sign-in sheets and photos remain on private models "
                    "(pass allow_public_vision=True to override)."
                )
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
        "name": f"{PROFILE_LABELS.get(profile_name, profile_name)} -> {target_provider_id}/{target_model_id}",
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
    default_agent: str = "活动材料专员",
    instructions: list[str] | None = None,
    skills: list[str] | None = None,
    mcp_servers: dict[str, Any] | None = None,
    allow_public_vision: bool = False,
) -> dict[str, Any]:
    """Compile a validated manifest + optional role policy into an OpenCode v2 opencode.json dict."""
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
            int(providers_out[pid].get("settings", {})[key])
            for pid, _ in resolved_profiles.values()
            if isinstance(providers_out[pid].get("settings", {}).get(key), (int, float))
        ]
        if vals:
            alias_settings[key] = max(vals)
        elif key in default_settings:
            alias_settings[key] = copy.deepcopy(default_settings[key])

    providers_out[ALIAS_PROVIDER_ID] = {
        "name": "ICH Model Profiles",
        **({"settings": alias_settings} if alias_settings else {}),
        "models": alias_models,
    }

    config: dict[str, Any] = {
        "update": "disable",
        "share": "disabled",
        "default_agent": default_agent,
        "model": f"{ALIAS_PROVIDER_ID}/default",
        "providers": providers_out,
    }

    if instructions:
        config["instructions"] = list(instructions)
    if skills:
        config["skills"] = list(skills)
    if mcp_servers:
        config["mcp"] = {"servers": copy.deepcopy(mcp_servers)}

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
            config["agents"] = {"build": {"hidden": True}}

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
    parser.add_argument("--default-agent", default="活动材料专员", help="Default primary agent ID")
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
    parser.add_argument("--allow-public-vision", action="store_true", help="Allow non-private vision profile")
    parser.add_argument("--check", action="store_true", help="Validate only; do not emit output")
    args = parser.parse_args(argv)

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    role_policy = json.loads(Path(args.policy).read_text(encoding="utf-8")) if args.policy else None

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
        base_url_overrides=_parse_kv_list(args.base_url),
        api_key_overrides=_parse_kv_list(args.api_key),
        default_agent=args.default_agent,
        instructions=args.instruction or None,
        skills=args.skill_dir or None,
        mcp_servers=mcp_servers or None,
        allow_public_vision=args.allow_public_vision,
    )

    if args.check:
        print(f"OK: {len(compiled['providers'])} providers, model={compiled['model']}")
        return 0

    rendered = json.dumps(compiled, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
