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
    assert compiled["default_agent"] == "活动材料专员"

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
    assert compiled["agents"] == {"build": {"hidden": True}}


def test_compile_cross_provider_profiles_and_vision_guard():
    m = _default_manifest()
    m["providers"]["cloud"] = {
        "name": "External Cloud",
        "package": "@opencode/ai/providers/openai-compatible",
        "privacy_tier": "public",
        "settings": {"baseURL": "https://cloud.example.invalid/v1", "apiKey": "{env:CLOUD_KEY}"},
        "models": {"big-writer": {"name": "Big Writer", "limit": {"context": 65536, "output": 8192}}},
    }
    m["profiles"]["writer"] = "cloud/big-writer"
    compiled = cm.compile_opencode_config(m, role_policy=_role_policy("editor"))
    assert compiled["providers"]["ich"]["models"]["writer"]["modelID"] == "big-writer"
    assert compiled["providers"]["ich"]["models"]["writer"]["settings"]["baseURL"] == "https://cloud.example.invalid/v1"
    assert compiled["providers"]["ich"]["models"]["vision"]["modelID"] == "qwen4-35b-a3b"

    # Routing vision to public provider is blocked by default
    bad = copy.deepcopy(m)
    bad["profiles"]["vision"] = "cloud/big-writer"
    with pytest.raises(cm.ManifestError, match="privacy_tier"):
        cm.compile_opencode_config(bad)

    # Explicit override allowed
    ok = cm.compile_opencode_config(bad, allow_public_vision=True)
    assert ok["providers"]["ich"]["models"]["vision"]["modelID"] == "big-writer"


def test_admin_policy_keeps_dev_agents_and_allows_custom():
    compiled = cm.compile_opencode_config(_default_manifest(), role_policy=_role_policy("admin"))
    assert "agents" not in compiled
    assert not any(p["action"] == "provider.use" for p in compiled["policies"])


def test_reviewer_policy_blocks_fill_tool():
    compiled = cm.compile_opencode_config(_default_manifest(), role_policy=_role_policy("reviewer"))
    assert {"action": "tool.use", "resource": "qj-ich-docx_fill_activity_docx:*", "effect": "deny"} in compiled["policies"]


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
    assert cm.default_agent_for_role("readonly") == "名录台账助手"
    assert cm.default_agent_for_role("reviewer") == "材料校对员"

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
