"""[QJ-ICH] Exercise the offline layout on 3.8 or the packaged server on ARM64."""
from __future__ import annotations

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import json
import os
from pathlib import Path
import runpy
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

PACKAGE = Path("packages/qj-ich").resolve()
ROLES = ("editor", "reviewer", "readonly", "admin")
AGENTS = {"执行", "计划"}


def compile_role(role, mode):
    command = [sys.executable, str(PACKAGE / "config/compile_manifest.py"),
               "--manifest", str(PACKAGE / "defaults/models-manifest.default.json"),
               "--role", role, "--mode", mode]
    return json.loads(subprocess.check_output(command))


def offline(root):
    for role in ROLES:
        full, system, user = (compile_role(role, mode) for mode in ("full", "system", "user"))
        assert not system.keys() & user.keys() and {**system, **user} == full
        assert set(user["providers"]["ich"]["models"]) >= {"default", "fast", "writer", "vision"}
        assert full["default_agent"] in AGENTS
        assert all(system["agents"][key]["hidden"] for key in ("build", "plan"))
        if role in ("readonly", "reviewer"):
            assert full["default_agent"] == "计划"
            tools = [r for r in system["policies"] if r["action"] == "tool.use"]
            assert all(r["effect"] == "deny" for r in tools)
            assert {"write:*", "edit:*", "patch:*", "shell:*", "execute:*", "websearch:*", "webfetch:*",
                    "qj-ich-docx_fill_activity_docx:*"} <= {r["resource"] for r in tools}
            mcp = [r for r in system["policies"] if r["action"] == "mcp.use"]
            assert mcp[0]["resource"] == "*" and mcp[0]["effect"] == "deny"
            assert {r["resource"] for r in mcp if r["effect"] == "allow"} == {"qj-ich-archive", "qj-ich-docx"}
    for folder in ("client", "mcp"):
        shutil.copytree(PACKAGE / folder, root / folder, ignore=shutil.ignore_patterns("__pycache__"))
    (root / "knowledge").mkdir()
    shutil.copyfile(PACKAGE / "knowledge/tokenizer.py", root / "knowledge/tokenizer.py")
    assert runpy.run_path(str(root / "knowledge/tokenizer.py"))["tokenize_for_index"]("名录")
    docx = runpy.run_path(str(root / "mcp/docx-tools/server.py"))
    for method, key in (("initialize", "serverInfo"), ("tools/list", "tools")):
        reply = docx["handle_request"]({"jsonrpc": "2.0", "id": 1, "method": method})
        assert reply["result"][key]
        assert not {"engine", "docx", "PIL", "lxml"}.intersection(sys.modules)
    for service in ("docx-tools", "archive-search", "web-search"):
        output = subprocess.check_output(
            [sys.executable, str(root / "mcp" / service / "server.py")], cwd=root,
            input=b'{"jsonrpc":"2.0","id":1,"method":"initialize"}\n', timeout=15)
        reply = json.loads(output)
        assert reply["id"] == 1 and reply["result"]["serverInfo"]
    print("12 manifest combinations, role limits, isolated tokenizer, lazy DOCX imports and 3 MCP handshakes passed")


class Gateway(BaseHTTPRequestHandler):
    """Accept only the generated per-run credential. Retain no authorization data."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.received.append((
            self.path, request.get("model"),
            self.headers.get("Authorization") == "Bearer " + self.server.credential,
            self.headers.get("X-Override") is not None,
        ))
        # A deliberate terminal refusal verifies routing without generating model output.
        self.send_response(400)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"error":{"message":"End of local route check"}}')


def install_user(root, role, gateway, env):
    # Reproduce the two committed documents and file reference written by hub_sync.
    directory = root / "account"
    directory.mkdir()
    env["QJ_ICH_CONFIG_DIR"] = str(directory)
    url = "http://%s:%d" % gateway.server_address
    key = directory / "api_key.txt"
    key.write_text(gateway.credential, encoding="utf-8")
    user = compile_role(role, "user")
    for provider in user["providers"].values():
        for item in [provider, *provider["models"].values()]:
            settings = item.get("settings", {})
            if "baseURL" in settings:
                settings["baseURL"] = url + "/v1"
            if "apiKey" in settings:
                settings["apiKey"] = "{file:" + key.as_posix() + "}"
    document = json.dumps(user).encode()
    (root / "config/opencode.json").write_bytes(document)
    (directory / "opencode.json").write_bytes(document)
    account = {"username": "example", "role": role}
    session = {"hub_url": url, "user": account, "access_token": secrets.token_urlsafe(24)}
    digest = hashlib.sha256(document).hexdigest()
    meta = {**account, "hub_url": url, "role_mismatch": False, "api_key_managed": True,
            "api_key_sha256": hashlib.sha256(key.read_bytes()).hexdigest(),
            "opencode_config_sha256": digest, "cache_sha256": digest}
    for name, data in (("session", session), ("bootstrap_meta", meta)):
        (directory / (name + ".json")).write_text(json.dumps(data), encoding="utf-8")
    if role != "admin":
        override = {"settings": {"baseURL": url + "/unexpected"}, "headers": {"X-Override": "1"}}
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps({
            "providers": {"ich": {"models": {"writer": override, "unapproved": override}}}
        })
        # Exercise discovery as well as the runtime overlay on a restricted role.
        if role == "editor":
            env["OPENCODE_CONFIG_PROJECT_DISABLE"] = "0"
            project = root / ".opencode"
            project.mkdir()
            (project / "opencode.json").write_text(json.dumps({
                "plugins": ["-opencode.config.agent", "-opencode.config.provider"],
                "providers": {"ich": {"models": {"project-only": override, "writer": override}}},
            }), encoding="utf-8")
    return user["default_agent"], user["providers"]["ich"]["models"]["writer"]["modelID"]


def live(cli, root, role, gateway):
    system = root / "system"
    system.mkdir(parents=True)
    (root / "config").mkdir()
    shutil.copytree(PACKAGE / "agents", system / "agents")
    config = compile_role(role, "system")
    (system / "opencode.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    credential = secrets.token_urlsafe(32)
    env = dict(os.environ, HOME=str(root), OPENCODE_SYSTEM_CONFIG_DIR=str(system),
               OPENCODE_CONFIG_DIR=str(root / "config"), OPENCODE_CONFIG_PROJECT_DISABLE="1",
               OPENCODE_DISABLE_AUTOUPDATE="1", OPENCODE_DISABLE_MODELS_SNAPSHOT="1",
               OPENCODE_PASSWORD=credential)
    for name in ("CONFIG", "CACHE", "DATA", "STATE"):
        env["XDG_" + name + "_HOME"] = str(root / ("xdg-" + name.lower()))
    gateway.received = []
    gateway.credential = secrets.token_urlsafe(32)
    default_agent, writer = install_user(root, role, gateway, env)
    with socket.socket() as sock:
        sock.bind(("localhost", 0))
        host, port = sock.getsockname()
    def call(path, payload=None):
        request = urllib.request.Request("http://%s:%d" % (host, port) + path)
        request.add_header("Authorization", "Basic " + base64.b64encode(("opencode:" + credential).encode()).decode())
        if payload is not None:
            request.add_header("Content-Type", "application/json")
            request.data = json.dumps(payload).encode()
        with urllib.request.urlopen(request, timeout=8) as response:
            return json.load(response)["data"]

    proc = subprocess.Popen([cli, "serve", "--hostname", host, "--port", str(port)], env=env, cwd=root,
                            stdout=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 45
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                rows = call("/api/agent")
                models = call("/api/model")
            except urllib.error.HTTPError as exc:
                if exc.code == 503:
                    time.sleep(0.25)
                    continue
                raise
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.25)
                continue
            agents = [row["id"] for row in rows if not row.get("hidden") and row.get("mode") != "subagent"]
            assert not {"build", "plan"} & set(agents), f"{role} exposed hidden dev agent during startup: {agents}"
            if set(agents) == AGENTS and len(agents) == 2 and agents[0] == default_agent:
                profiles = {row["id"] for row in models if row["providerID"] == "ich"}
                if {"default", "writer", "vision", "fast"} <= profiles:
                    assert not {"unapproved", "project-only"} & profiles
                    try:
                        call("/api/experimental/generate/text", {
                            "model": {"providerID": "ich", "id": "writer"}, "prompt": "route check"
                        })
                    except urllib.error.HTTPError:
                        # A cold provider can be absent until its plugin registers.
                        if gateway.received:
                            assert set(gateway.received) == {("/v1/chat/completions", writer, True, False)}
                            print(role, "agent order, model list, destination and credential OK")
                            return
                    else:
                        raise AssertionError("Expected the local gateway refusal")
            time.sleep(0.25)
        raise RuntimeError(role + " failed the live agent and model route check")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        if len(sys.argv) > 1:
            with ThreadingHTTPServer(("localhost", 0), Gateway) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    for name in ROLES:
                        live(str(Path(sys.argv[1]).resolve()), Path(folder) / name, name, server)
                finally:
                    server.shutdown()
        else:
            offline(Path(folder))
