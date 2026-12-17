"""Environment-driven settings for qj-ich-hub."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT_GUESS = SERVICE_ROOT.parent.parent


def _normalize_prefix(raw: str) -> str:
    s = (raw or "").strip()
    if not s or s == "/":
        return ""
    if not s.startswith("/"):
        s = "/" + s
    return s.rstrip("/")


@dataclass(frozen=True)
class HubSettings:
    host: str
    port: int
    prefix: str
    data_dir: Path
    db_path: Path
    master_key_file: Path
    jwt_secret_file: Path
    initial_admin_file: Path
    initial_admin_password: str | None
    basalt_panel_dir: Path | None
    defaults_dir: Path
    compile_manifest_path: Path
    llm_base_url: str | None
    access_ttl_s: int
    refresh_ttl_s: int
    login_rate_limit: int
    login_rate_window_s: int
    trust_proxy_headers: bool
    web_dir: Path
    mcp_docx_server: str
    mcp_default_template: str
    mcp_archive_server: str
    mcp_catalog_db: str
    mcp_search_server: str
    mcp_search_provider: str
    mcp_searxng_url: str | None
    instructions_path: str
    skills_dir: str

    @classmethod
    def from_env(cls) -> "HubSettings":
        data_dir = Path(os.environ.get("QJ_HUB_DATA_DIR", str(SERVICE_ROOT / "data"))).expanduser().resolve()
        db_path = Path(os.environ.get("QJ_HUB_DB", str(data_dir / "hub.db"))).expanduser().resolve()
        master_key_file = Path(os.environ.get("QJ_HUB_MASTER_KEY_FILE", str(data_dir / "master.key"))).expanduser().resolve()
        jwt_secret_file = Path(os.environ.get("QJ_HUB_JWT_SECRET_FILE", str(data_dir / "jwt.secret"))).expanduser().resolve()
        initial_admin_file = Path(os.environ.get("QJ_HUB_INITIAL_ADMIN_FILE", str(data_dir / "initial_admin.txt"))).expanduser().resolve()
        init_pw = os.environ.get("QJ_HUB_INITIAL_ADMIN_PASSWORD", "").strip() or None

        panel_raw = os.environ.get("QJ_HUB_BASALT_PANEL_DIR", "").strip()
        basalt_panel_dir = Path(panel_raw).expanduser().resolve() if panel_raw else None

        default_pkg = REPO_ROOT_GUESS / "packages" / "qj-ich"
        defaults_dir = Path(os.environ.get("QJ_HUB_DEFAULTS_DIR", str(default_pkg / "defaults"))).expanduser().resolve()
        compile_manifest_path = Path(
            os.environ.get("QJ_HUB_COMPILE_MANIFEST", str(default_pkg / "config" / "compile_manifest.py"))
        ).expanduser().resolve()

        return cls(
            host=os.environ.get("QJ_HUB_HOST", "127.0.0.1").strip() or "127.0.0.1",
            port=int(os.environ.get("QJ_HUB_PORT", "18095")),
            prefix=_normalize_prefix(os.environ.get("QJ_HUB_PREFIX", "/ich-hub")),
            data_dir=data_dir,
            db_path=db_path,
            master_key_file=master_key_file,
            jwt_secret_file=jwt_secret_file,
            initial_admin_file=initial_admin_file,
            initial_admin_password=init_pw,
            basalt_panel_dir=basalt_panel_dir,
            defaults_dir=defaults_dir,
            compile_manifest_path=compile_manifest_path,
            llm_base_url=os.environ.get("QJ_HUB_LLM_BASE_URL", "").strip() or None,
            access_ttl_s=max(300, int(os.environ.get("QJ_HUB_ACCESS_TTL", "3600"))),
            refresh_ttl_s=max(3600, int(os.environ.get("QJ_HUB_REFRESH_TTL", str(14 * 86400)))),
            login_rate_limit=max(1, int(os.environ.get("QJ_HUB_LOGIN_RATE_LIMIT", "10"))),
            login_rate_window_s=max(10, int(os.environ.get("QJ_HUB_LOGIN_RATE_WINDOW", "60"))),
            trust_proxy_headers=os.environ.get("QJ_HUB_TRUST_PROXY_HEADERS", "0").strip() == "1",
            web_dir=SERVICE_ROOT / "web",
            mcp_docx_server=os.environ.get("QJ_HUB_MCP_DOCX_SERVER", "/opt/qj-ich/mcp/docx-tools/server.py"),
            mcp_default_template=os.environ.get(
                "QJ_HUB_MCP_DEFAULT_TEMPLATE", "/opt/qj-ich/templates/activity/default-template.docx"
            ),
            mcp_archive_server=os.environ.get("QJ_HUB_MCP_ARCHIVE_SERVER", "/opt/qj-ich/mcp/archive-search/server.py"),
            mcp_catalog_db=os.environ.get("QJ_HUB_MCP_CATALOG_DB", "/opt/qj-ich/data/catalog.db"),
            mcp_search_server=os.environ.get("QJ_HUB_MCP_SEARCH_SERVER", "/opt/qj-ich/mcp/web-search/server.py"),
            mcp_search_provider=os.environ.get("QJ_HUB_MCP_SEARCH_PROVIDER", "duckduckgo"),
            mcp_searxng_url=os.environ.get("QJ_HUB_MCP_SEARXNG_URL", "").strip() or None,
            instructions_path=os.environ.get("QJ_HUB_INSTRUCTIONS_PATH", "/opt/qj-ich/AGENTS.md"),
            skills_dir=os.environ.get("QJ_HUB_SKILLS_DIR", "/opt/qj-ich/skills"),
        )
