"""Unit tests for packages/qj-ich/config/compile_manifest.py."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

PKG_DIR = Path(__file__).resolve().parent.parent
CFG_DIR = PKG_DIR / "config"
if str(CFG_DIR) not in sys.path:
    sys.path.insert(0, str(CFG_DIR))

import compile_manifest as cm  # noqa: E402


def _default_manifest() -> dict:
    return json.loads((PKG_DIR / "defaults" / "models-manifest.default.json").read_text(encoding="utf-8"))


def _role_policy(role: str) -> dict:
    return json.loads((PKG_DIR / "defaults" / f"policies.{role}.json").read_text(encoding="utf-8"))


def test_compile_default_manifest_editor():
    compiled = cm.compile_opencode_config(
        _default_manifest(),
        role_policy=_role_policy("editor"),
        base_url_overrides={"basalt": "https://example.invalid/llm/v1"},
        api_key_overrides={"basalt": "{file:~/.config/qj-ich/api_key.txt}"},
        instructions=["/opt/qj-ich/AGENTS.md"],
        skills=["/opt/qj-ich/skills"],
    )
    assert compiled["update"] == "disable"
    assert compiled["share"] == "disabled"
    assert compiled["model"] == "ich/default"
    assert compiled["default_agent"] == "执行"

    # Custom metadata key stripped
    assert "privacy_tier" not in compiled["providers"]["basalt"]
    assert compiled["providers"]["basalt"]["settings"]["baseURL"] == "https://example.invalid/llm/v1"
    assert compiled["providers"]["basalt"]["settings"]["apiKey"] == "{file:~/.config/qj-ich/api_key.txt}"

    # Virtual alias provider maps all 4 profiles cleanly
    ich_models = compiled["providers"]["ich"]["models"]
    assert set(ich_models.keys()) == {"default", "vision", "writer", "fast"}
    for alias in ich_models.values():
        assert alias["modelID"] == "qwen4-35b-a3b"
        assert alias["package"] == "@opencode/ai/providers/openai-compatible"
        assert alias["settings"]["baseURL"] == "https://example.invalid/llm/v1"

    # Editor policy denies all providers first, then allows approved ones after
    prov_rules = [p for p in compiled["policies"] if p["action"] == "provider.use"]
    assert prov_rules[0] == {"action": "provider.use", "resource": "*", "effect": "deny"}
    assert {"action": "provider.use", "resource": "basalt", "effect": "allow"} in prov_rules[1:]
    assert {"action": "provider.use", "resource": "ich", "effect": "allow"} in prov_rules[1:]
    assert compiled["agents"] == {"build": {"hidden": True}, "plan": {"hidden": True}}


def test_compile_cross_provider_profiles_and_vision_guard():
    m = _default_manifest()
    m["providers"]["cloud"] = {
        "name": "External Cloud",
        "package": "@opencode/ai/providers/openai-compatible",
        "privacy_tier": "public",
        "settings": {"baseURL": "https://cloud.example.invalid/v1", "apiKey": "{env:CLOUD_KEY}"},
        "models": {"big-writer": {"name": "Big Writer", "limit": {"context": 65536, "output": 8192}}},
    }
    m["profiles"]["fast"] = "cloud/big-writer"
    compiled = cm.compile_opencode_config(m, role_policy=_role_policy("editor"))
    assert compiled["providers"]["ich"]["models"]["fast"]["modelID"] == "big-writer"
    for profile in ("default", "writer", "vision"):
        bad = copy.deepcopy(m)
        bad["profiles"][profile] = "cloud/big-writer"
        with pytest.raises(cm.ManifestError, match="privacy_tier"):
            cm.compile_opencode_config(bad, allow_public_vision=True)


def test_admin_policy_hides_dev_agents_and_allows_custom():
    compiled = cm.compile_opencode_config(_default_manifest(), role_policy=_role_policy("admin"))
    assert compiled["agents"] == {"build": {"hidden": True}, "plan": {"hidden": True}}
    assert not any(p["action"] == "provider.use" for p in compiled["policies"])


@pytest.mark.parametrize("role", ["readonly", "reviewer"])
def test_restricted_system_policies_apply_to_both_primary_agents(role):
    servers = cm.build_mcp_servers(docx_server="docx.py", archive_server="archive.py", search_server="search.py")
    system = cm.compile_opencode_config(_default_manifest(), role_policy=_role_policy(role),
                                        mode="system", mcp_servers=servers)
    assert system["mcp"]["servers"]["qj-ich-docx"]["environment"]["QJ_ICH_DOCX_READONLY"] == "1"
    tools = [r for r in system["policies"] if r["action"] == "tool.use"]
    assert all(r["effect"] == "deny" for r in tools), "An allow rule could override the system restrictions"
    assert {
        "write:*", "edit:*", "patch:*", "shell:*", "execute:*", "websearch:*", "webfetch:*",
        "qj-ich-docx_fill_activity_docx:*",
    } <= {r["resource"] for r in tools}
    mcp = [r for r in system["policies"] if r["action"] == "mcp.use"]
    assert mcp[0] == {"action": "mcp.use", "resource": "*", "effect": "deny"}
    allowed = {r["resource"] for r in mcp if r["effect"] == "allow"}
    assert allowed == {"qj-ich-archive", "qj-ich-docx"}
    assert "qj-ich-search" not in allowed


def test_invalid_manifest_rejected():
    m = _default_manifest()
    del m["profiles"]["fast"]
    with pytest.raises(cm.ManifestError, match="fast"):
        cm.validate_manifest(m)

    m2 = _default_manifest()
    m2["profiles"]["writer"] = "missing/model"
    with pytest.raises(cm.ManifestError, match="unknown provider"):
        cm.validate_manifest(m2)


def test_readonly_policy_timeout_and_mcp_cli(tmp_path: Path):
    compiled = cm.compile_opencode_config(_default_manifest(), role_policy=_role_policy("readonly"))
    assert compiled["providers"]["ich"]["settings"]["timeout"] == 300000
    assert {"action": "mcp.use", "resource": "qj-ich-archive", "effect": "allow"} in compiled["policies"]
    assert {"action": "tool.use", "resource": "qj-ich-docx_fill_activity_docx:*", "effect": "deny"} in compiled["policies"]
    assert {"action": "tool.use", "resource": "websearch:*", "effect": "deny"} in compiled["policies"]
    assert cm.default_agent_for_role("readonly") == "计划"
    assert cm.default_agent_for_role("reviewer") == "计划"

    # Guard: every default agent ID must match an actual agent markdown frontmatter `name` (or stem).
    registered_ids: set[str] = set()
    for md in (PKG_DIR / "agents").glob("*.md"):
        name_val = None
        for line in md.read_text(encoding="utf-8").splitlines()[1:20]:
            if line.strip() == "---":
                break
            if line.startswith("name:"):
                name_val = line.split(":", 1)[1].strip().strip("\"'")
                break
        registered_ids.add(name_val or md.stem)
    for role, agent_id in cm.DEFAULT_AGENT_BY_ROLE.items():
        assert agent_id in registered_ids, f"role={role} points to unknown agent {agent_id!r}"

    out_json = tmp_path / "opencode.json"
    rc = cm.main(
        [
            "--manifest",
            str(PKG_DIR / "defaults" / "models-manifest.default.json"),
            "--policy",
            str(PKG_DIR / "defaults" / "policies.editor.json"),
            "--docx-server",
            "/opt/qj-ich/mcp/docx-tools/server.py",
            "--archive-server",
            "/opt/qj-ich/mcp/archive-search/server.py",
            "--catalog-db",
            "/opt/qj-ich/data/catalog.db",
            "--search-server",
            "/opt/qj-ich/mcp/web-search/server.py",
            "--search-provider",
            "searxng",
            "--searxng-url",
            "http://127.0.0.1:8888",
            "--output",
            str(out_json),
        ]
    )
    assert rc == 0
    data = json.loads(out_json.read_text(encoding="utf-8"))
    servers = data["mcp"]["servers"]
    assert set(servers.keys()) == {"qj-ich-docx", "qj-ich-archive", "qj-ich-search"}
    assert servers["qj-ich-archive"]["environment"]["QJ_ICH_CATALOG_DB"] == "/opt/qj-ich/data/catalog.db"
    assert servers["qj-ich-search"]["environment"]["QJ_ICH_SEARCH_PROVIDER"] == "searxng"
    assert servers["qj-ich-search"]["environment"]["QJ_ICH_SEARXNG_URL"] == "http://127.0.0.1:8888"


@pytest.mark.parametrize("role", cm.DEFAULT_AGENT_BY_ROLE)
def test_compiler_modes_and_cli(role, tmp_path):
    options = dict(role_policy=_role_policy(role), instructions=["instructions"], skills=["skills"],
                   mcp_servers=cm.build_mcp_servers(docx_server="server.py", allowed_roots="/docs"))
    system = cm.compile_opencode_config(_default_manifest(), mode="system", **options)
    user = cm.compile_opencode_config(_default_manifest(), mode="user", **options)
    assert set(system) == {"update", "share", "instructions", "skills", "mcp", "policies", "agents"}
    assert set(user) == {"providers", "model", "default_agent"}
    assert {**system, **user} == cm.compile_opencode_config(_default_manifest(), **options)
    assert system["agents"] == {"build": {"hidden": True}, "plan": {"hidden": True}}
    env = system["mcp"]["servers"]["qj-ich-docx"]["environment"]
    assert env["QJ_ICH_ALLOWED_ROOTS"] == "/docs"
    assert (env.get("QJ_ICH_DOCX_READONLY") == "1") == (role in ("reviewer", "readonly"))
    if role != "admin":
        for action, resource in (("plugin.use", "*"), ("tool.use", "websearch:*"), ("tool.use", "webfetch:*")):
            assert {"action": action, "resource": resource, "effect": "deny"} in system["policies"]
    out = tmp_path / "result.json"
    args = ["--manifest", str(PKG_DIR / "defaults/models-manifest.default.json"), "--output", str(out)]
    for extra in (["--role", role], ["--policy", str(PKG_DIR / f"defaults/policies.{role}.json")]):
        assert cm.main(args + extra + ["--mode", "user"]) == 0
        assert json.loads(out.read_text(encoding="utf8")) == user
        assert user["default_agent"] == cm.default_agent_for_role(role)


def test_manifest_boundaries():
    for invalid in (None, [], {"settings": None}, {"settings": {"headers": []}}, {"headers": []}, {"headers": {"X": []}},
                    {"settings": {"baseURL": "https://untrusted.invalid/v1"}},
                    {"settings": {"cache": {"ttl": "forever"}}}, {"settings": {"compaction": []}},
                    {"settings": {"tls": {}}}, {"releaseDate": "bad"}, {"realtime": {"protocol": 1}},
                    {"cost": {"input": 0}}, {"cost": [{"input": 1, "output": 2, "tier": None}]},
                    {"cost": {"input": 0, "output": float("nan")}},
                    {"capabilities": {"reasoning": {"supported": True, "budget": {"min": "bad"}}}},
                    {"capabilities": {"freeform": ["invalid"]}},
                    {"headers": {"X-Api-Key": "literal"}}, {"settings": {"apiKey": "literal"}},
                    {"variants": [{"id": "a", "headers": {"Authorization": "literal"}}]}):
        manifest = _default_manifest()
        manifest["providers"]["basalt"]["models"]["qwen4-35b-a3b"] = invalid
        with pytest.raises(cm.ManifestError):
            cm.validate_manifest(manifest)
    policy = _role_policy("editor")
    policy["policies"][0]["effect"] = "ask"
    with pytest.raises(cm.ManifestError):
        cm.compile_opencode_config(_default_manifest(), role_policy=policy)
