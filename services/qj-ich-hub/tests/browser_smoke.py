"""Offline UI smoke test. Run with Python and a locally installed Playwright Chromium."""
from __future__ import annotations

import argparse
import secrets
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright


def run(screenshot: Path | None = None) -> None:
    html = (Path(__file__).resolve().parents[1] / "web/index.html").read_text(encoding="utf8")
    current = {"user": {"username": "admin", "role": "admin", "display_name": "示例管理员"}}
    refreshes = []
    errors = []
    exports = []

    def router(route):
        request = route.request
        parsed = urlsplit(request.url)
        path = parsed.path
        if path == "/ich-hub/":
            return route.fulfill(content_type="text/html; charset=utf-8", body=html)
        assert path.startswith("/ich-hub/api/v1/"), path
        endpoint = path.split("/api/v1/")[1]
        if endpoint == "auth/login":
            return route.fulfill(json={**current, "access_token": "expired", "refresh_token": secrets.token_hex()})
        if endpoint == "auth/refresh":
            refreshes.append(request.post_data_json["refresh_token"])
            if len(refreshes) > 1:
                return route.fulfill(status=401, json={})
            return route.fulfill(json={**current, "access_token": "new", "refresh_token": secrets.token_hex()})
        if request.headers.get("authorization") != "Bearer new":
            return route.fulfill(status=401, json={})
        if endpoint == "admin/users" and request.method == "POST":
            return route.fulfill(json={"user": request.post_data_json, "initial_password": "示例<em>未解析</em>"})
        if endpoint == "admin/audit.csv":
            offset = int(parse_qs(parsed.query)["offset"][0])
            exports.append(offset)
            if offset:
                assert parse_qs(parsed.query)["max_id"] == ["50001"]
            return route.fulfill(body="id\n1\n", content_type="text/csv", headers={
                "X-Audit-Max-Id": "50001", "X-Audit-Total": "50001", "X-Audit-Exported": "1" if offset else "50000",
                "X-Audit-Truncated": "false" if offset else "true", "X-Audit-Next-Offset": "50001" if offset else "50000",
            })
        if endpoint == "admin/audit":
            offset = int(parse_qs(parsed.query)["offset"][0])
            items = [{"ts": "2026-01-01", "username": "example", "role": "editor",
                      "event_type": "tool.call", "status": "ok"}] * (1 if offset else 100)
            return route.fulfill(json={"total": 101, "offset": offset, "items": items})
        return route.fulfill(json={
            "admin/stats": {"users_total": 1, "users_enabled": 1, "manifest_version": 1, "audit_today": 1, "audit_total": 101},
            "admin/models": {"current": {"version": 1, "manifest": {}}, "history": []},
            "admin/policies": {"policies": []}, "admin/users": {"users": []}, "auth/logout": {},
        }[endpoint])

    with sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", router)
        page.goto("https://hub.invalid/ich-hub/")
        page.fill("#lUser", "admin")
        page.fill("#lPass", secrets.token_urlsafe())
        page.click("#loginForm button")
        expect(page.locator("#auditMeta")).to_contain_text("101")
        assert len(refreshes) == 1
        for action in ("#closeSecret", "[data-tab=audit]"):
            page.fill("#nuUser", "example")
            page.fill("#nuName", "示例")
            page.click("#createUserForm button")
            expect(page.locator("#secretOnce")).to_contain_text("<em>")
            assert page.locator("#secretOnce em").count() == 0
            page.click(action)
            expect(page.locator("#secretOnce")).to_be_empty()
        page.click("#nextAudit")
        expect(page.locator("#nextAudit")).to_be_disabled()
        expect(page.locator("#auditBody tr")).to_have_count(1)
        page.click("#prevAudit")
        expect(page.locator("#auditBody tr")).to_have_count(100)
        page.click("#btnExportCsv")
        expect(page.locator("#exportMeta")).to_contain_text("截断")
        for width, height in ((1920, 1080), (1440, 900), (768, 1024), (390, 844), (360, 740)):
            page.set_viewport_size({"width": width, "height": height})
            overflow = page.evaluate("document.documentElement.scrollWidth - innerWidth")
            print(width, "overflow", overflow)
            assert overflow <= 2
            assert page.locator("#btnExportCsv").evaluate("button => button.offsetHeight <= 44")
            if screenshot and width in (1440, 390):
                page.screenshot(path=str(screenshot / f"qa-{width}.png"))
        page.click("#moreCsv")
        expect(page.locator("#exportMeta")).to_contain_text("导出完成")
        assert exports == [0, 50000]
        page.evaluate("sessionStorage.setItem('qj_hub_token', 'expired')")
        page.reload()
        expect(page.locator("#viewLogin")).to_be_visible()
        page.wait_for_function("!sessionStorage.getItem('qj_hub_refresh')")
        assert len(refreshes) == 2 and refreshes[0] != refreshes[1]
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot", type=Path)
    run(parser.parse_args().screenshot)
