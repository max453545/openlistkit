from __future__ import annotations

import json
import os
import re
import time
import uuid
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any, TypeVar

import httpx
import pytest
from playwright.sync_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    expect,
    sync_playwright,
)

T = TypeVar("T")

API_BASE_URL = os.environ.get("API_BASE_URL", "http://localhost:8000").rstrip("/")
WEB_BASE_URL = os.environ.get("WEB_BASE_URL", "http://localhost:3000").rstrip("/")
MAILPIT_API_URL = os.environ.get("MAILPIT_API_URL", "http://localhost:8025").rstrip("/")


def _uid(prefix: str = "pw") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _poll_until(
    fn: Callable[[], T | None],
    timeout: float = 25.0,
    interval: float = 0.25,
    description: str = "condition",
) -> T:
    deadline = time.monotonic() + timeout
    last_exc: Exception | None = None
    while time.monotonic() < deadline:
        try:
            res = fn()
            if res is not None and res is not False:
                return res
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
        time.sleep(interval)
    if last_exc is not None:
        raise TimeoutError(f"Timed out waiting for {description}: {last_exc}") from last_exc
    raise TimeoutError(f"Timed out waiting for {description} after {timeout}s")


def _launch_browser(pw: Playwright) -> Browser:
    launch_kwargs: dict[str, Any] = {
        "headless": True,
        "args": ["--no-sandbox", "--disable-dev-shm-usage"],
    }
    exec_path = os.environ.get("PLAYWRIGHT_EXECUTABLE_PATH", "").strip()
    if exec_path:
        launch_kwargs["executable_path"] = exec_path
    elif Path("/usr/bin/google-chrome").exists():
        launch_kwargs["executable_path"] = "/usr/bin/google-chrome"
    return pw.chromium.launch(**launch_kwargs)


@pytest.fixture(scope="session")
def api_client() -> Generator[httpx.Client, None, None]:
    with httpx.Client(base_url=API_BASE_URL, timeout=20.0) as client:
        yield client


@pytest.fixture(scope="session")
def mailpit_client() -> Generator[httpx.Client, None, None]:
    with httpx.Client(base_url=MAILPIT_API_URL, timeout=15.0) as client:
        yield client


@pytest.fixture(scope="session")
def browser() -> Generator[Browser, None, None]:
    with sync_playwright() as pw:
        br = _launch_browser(pw)
        try:
            yield br
        finally:
            br.close()


@pytest.fixture()
def tracked_page(browser: Browser) -> Generator[tuple[Page, list[str], list[str]], None, None]:
    context: BrowserContext = browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    page.set_default_timeout(15000)
    page_errors: list[str] = []
    server_errors: list[str] = []

    page.on("pageerror", lambda err: page_errors.append(str(err)))
    page.on(
        "response",
        lambda resp: server_errors.append(f"{resp.status} {resp.url}") if resp.status >= 500 else None,
    )
    try:
        yield page, page_errors, server_errors
    finally:
        context.close()


def _assert_clean_runtime(page_errors: list[str], server_errors: list[str]) -> None:
    assert page_errors == [], f"Uncaught browser page errors: {page_errors}"
    assert server_errors == [], f"HTTP >= 500 responses observed: {server_errors}"


def _signup_via_ui(page: Page, tag: str) -> dict[str, str]:
    full_name = f"Playwright Operator {tag}"
    workspace_name = f"PW Workspace {tag}"
    email = f"{tag}@pw.openlistkit.local"
    password = f"Pass!{tag}99"

    page.goto(f"{WEB_BASE_URL}/signup", wait_until="networkidle")
    page.locator("#signup-name").fill(full_name)
    page.locator("#signup-workspace").fill(workspace_name)
    page.locator("#signup-email").fill(email)
    page.locator("#signup-password").fill(password)
    page.get_by_role("button", name="Create Workspace").click()
    page.wait_for_url("**/leads", timeout=15000)
    expect(page.locator("h1")).to_have_text("AI Lead Search & Lists", timeout=15000)
    expect(page.get_by_text(workspace_name).first).to_be_visible(timeout=15000)

    return {
        "full_name": full_name,
        "workspace_name": workspace_name,
        "email": email,
        "password": password,
    }


def _register_workspace_api(api_client: httpx.Client, tag: str) -> dict[str, Any]:
    email = f"{tag}@pw-api.openlistkit.local"
    password = f"Pass!{tag}99"
    resp = api_client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": f"API Operator {tag}",
            "workspace_name": f"API WS {tag}",
        },
    )
    assert resp.status_code == 201, f"register failed: {resp.status_code} {resp.text}"
    data = resp.json()
    ws_id = str(data["workspace"]["id"])
    return {
        "email": email,
        "password": password,
        "token": data["access_token"],
        "workspace_id": ws_id,
        "headers": {
            "Authorization": f"Bearer {data['access_token']}",
            "X-Workspace-Id": ws_id,
        },
    }


def test_browser_signup_and_authenticated_navigation(
    tracked_page: tuple[Page, list[str], list[str]],
) -> None:
    page, page_errors, server_errors = tracked_page
    tag = _uid("nav")
    creds = _signup_via_ui(page, tag)

    routes_and_headings = [
        ("/enrichment", "Enrichment & Verification"),
        ("/mailboxes", "Mailboxes, Domains & Warmup"),
        ("/domains", "Mailboxes, Domains & Warmup"),
        ("/campaigns", "Outbound Campaigns"),
        ("/inbox", "Master Inbox"),
        ("/integrations", "Integrations, MCP & Human Approvals"),
        ("/settings", "Workspace Settings & Governance"),
    ]

    for route, heading in routes_and_headings:
        page.goto(f"{WEB_BASE_URL}{route}", wait_until="networkidle")
        expect(page.locator("h1")).to_have_text(heading, timeout=15000)
        expect(page.get_by_text(creds["workspace_name"]).first).to_be_visible(timeout=15000)
        expect(page.get_by_text("Sign in to access your workspace")).to_have_count(0)
        if route == "/domains":
            expect(page.get_by_text("Add Sending Domain")).to_be_visible(timeout=15000)

    # Reload /settings and verify session persists from localStorage
    page.reload(wait_until="networkidle")
    expect(page.locator("h1")).to_have_text("Workspace Settings & Governance", timeout=15000)
    expect(page.get_by_text(creds["workspace_name"]).first).to_be_visible(timeout=15000)
    expect(page.get_by_text(creds["email"]).first).to_be_visible(timeout=15000)
    expect(page.get_by_text("Sign in to access your workspace")).to_have_count(0)

    _assert_clean_runtime(page_errors, server_errors)


def test_browser_domains_and_mailboxes_ui_mutations(
    tracked_page: tuple[Page, list[str], list[str]],
) -> None:
    page, page_errors, server_errors = tracked_page
    tag = _uid("mut")
    _signup_via_ui(page, tag)

    # 1. Create Managed Domain on /domains and verify SPF/DKIM/DMARC entry renders
    domain_name = f"{tag}.openlistkit.invalid"
    page.goto(f"{WEB_BASE_URL}/domains", wait_until="networkidle")
    expect(page.get_by_text("Add Sending Domain")).to_be_visible(timeout=15000)

    page.locator('input[placeholder="mail.acme.io"]').fill(domain_name)
    page.get_by_role("button", name="Add Domain").click()

    expect(page.locator("h3", has_text=domain_name)).to_be_visible(timeout=15000)
    expect(page.get_by_text("TXT (SPF)")).to_be_visible()
    expect(page.get_by_text("TXT (DKIM)")).to_be_visible()
    expect(page.get_by_text("TXT (DMARC)")).to_be_visible()
    expect(page.get_by_text("v=spf1", exact=False).first).to_be_visible()
    expect(page.get_by_text("v=DKIM1;", exact=False).first).to_be_visible()
    expect(page.get_by_text("v=DMARC1;", exact=False).first).to_be_visible()

    # 2. Connect Mailpit Mailbox on /mailboxes and verify it renders in list
    mb_email = f"sender-{tag}@outreach.openlistkit.local"
    page.goto(f"{WEB_BASE_URL}/mailboxes", wait_until="networkidle")
    page.get_by_role("button", name="Connect Mailbox").click()
    expect(page.get_by_text("Connect Sending Mailbox")).to_be_visible(timeout=10000)

    page.get_by_role("button", name="Mailpit Local Preset").click()
    page.locator('input[placeholder="sender@acme.io"]').fill(mb_email)
    page.locator('input[placeholder="Alex from Acme"]').fill(f"PW Sender {tag}")
    page.get_by_role("button", name="Save Mailbox").click()

    expect(page.locator("h3", has_text=mb_email)).to_be_visible(timeout=15000)
    expect(page.get_by_text("mailpit:1025", exact=False).first).to_be_visible()

    page.get_by_role("button", name="Test Connection").first.click()
    expect(page.get_by_text("SMTP: OK")).to_be_visible(timeout=15000)

    _assert_clean_runtime(page_errors, server_errors)


def test_browser_mcp_approval_queue_click_flow(
    api_client: httpx.Client,
    tracked_page: tuple[Page, list[str], list[str]],
) -> None:
    page, page_errors, server_errors = tracked_page
    tag = _uid("mcp")
    ws = _register_workspace_api(api_client, tag)
    supp_email = f"mcp-dnc-{tag}@prospect.openlistkit.local"

    # Trigger gated MCP add_suppression_entry tool call via JSON-RPC
    rpc_resp = api_client.post(
        "/mcp",
        headers={
            **ws["headers"],
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "add_suppression_entry",
                "arguments": {"email": supp_email, "reason": "manual"},
            },
        },
    )
    assert rpc_resp.status_code == 200, rpc_resp.text
    if "text/event-stream" in rpc_resp.headers.get("content-type", ""):
        rpc_body = next(
            json.loads(line[5:].strip())
            for line in rpc_resp.text.splitlines()
            if line.startswith("data:") and line[5:].strip()
        )
    else:
        rpc_body = rpc_resp.json()

    text_payload = next(item["text"] for item in rpc_body["result"]["content"] if item.get("type") == "text")
    gate = json.loads(text_payload)
    assert gate["status"] == "approval_required"
    approval_id = str(gate["approval_id"])

    # Sign in via /login UI form
    page.goto(f"{WEB_BASE_URL}/login", wait_until="networkidle")
    page.locator("#login-email").fill(ws["email"])
    page.locator("#login-password").fill(ws["password"])
    page.get_by_role("button", name="Sign In").click()
    page.wait_for_url("**/leads", timeout=15000)

    # Open /approvals/{approval_id} and approve via UI click
    page.goto(f"{WEB_BASE_URL}/approvals/{approval_id}", wait_until="networkidle")
    expect(page.get_by_text("add_suppression_entry")).to_be_visible(timeout=15000)
    expect(page.get_by_text(supp_email).first).to_be_visible(timeout=15000)

    page.get_by_role("button", name="Approve & Execute Tool").click()
    expect(page.get_by_text("executed", exact=False).first).to_be_visible(timeout=15000)
    expect(page.get_by_text("Execution Output")).to_be_visible(timeout=15000)

    # Confirm suppression entry persisted in backend API
    sup_resp = api_client.get("/api/v1/suppression", headers=ws["headers"])
    assert sup_resp.status_code == 200, sup_resp.text
    assert any(entry["email"].lower() == supp_email.lower() for entry in sup_resp.json())

    _assert_clean_runtime(page_errors, server_errors)


def test_browser_unsubscribe_page_flow(
    api_client: httpx.Client,
    mailpit_client: httpx.Client,
    tracked_page: tuple[Page, list[str], list[str]],
) -> None:
    page, page_errors, server_errors = tracked_page
    tag = _uid("unsub")
    ws = _register_workspace_api(api_client, tag)
    smtp_host = os.environ.get("E2E_SMTP_HOST")
    smtp_port = int(os.environ.get("E2E_SMTP_PORT", "1025"))
    if not smtp_host:
        smtp_host = "mailpit"

    sender_email = f"unsub-sender-{tag}@outreach.openlistkit.local"
    mb_resp = api_client.post(
        "/api/v1/mailboxes",
        headers=ws["headers"],
        json={
            "email": sender_email,
            "display_name": "Unsub Sender",
            "provider": "mailpit",
            "smtp_host": smtp_host,
            "smtp_port": smtp_port,
            "smtp_use_tls": False,
            "daily_limit": 50,
        },
    )
    assert mb_resp.status_code == 201, mb_resp.text
    mailbox_id = str(mb_resp.json()["id"])

    contact_email = f"optout-{tag}@prospect.openlistkit.local"
    contact = api_client.post(
        "/api/v1/contacts",
        headers=ws["headers"],
        json={"email": contact_email, "first_name": "Pat", "last_name": "Optout"},
    ).json()

    camp_resp = api_client.post(
        "/api/v1/campaigns",
        headers=ws["headers"],
        json={
            "name": f"PW Unsub {tag}",
            "mailbox_ids": [mailbox_id],
            "send_window_start": "00:00",
            "send_window_end": "23:59",
            "timezone": "UTC",
            "include_unsubscribe": True,
        },
    )
    assert camp_resp.status_code == 201, camp_resp.text
    camp_id = str(camp_resp.json()["id"])

    api_client.put(
        f"/api/v1/campaigns/{camp_id}/steps",
        headers=ws["headers"],
        json={
            "steps": [
                {
                    "step_order": 1,
                    "delay_days": 0,
                    "subject_template": f"[{tag}] Hello {{{{first_name}}}}",
                    "body_template": "Opt-out flow test message.",
                    "is_reply_in_thread": True,
                }
            ]
        },
    )
    api_client.post(
        f"/api/v1/campaigns/{camp_id}/enroll",
        headers=ws["headers"],
        json={"contact_ids": [contact["id"]]},
    )
    start_resp = api_client.post(f"/api/v1/campaigns/{camp_id}/start", headers=ws["headers"])
    assert start_resp.status_code == 200, start_resp.text

    def _find_unsubscribe_token() -> str | None:
        r = mailpit_client.get("/api/v1/messages", params={"limit": 100})
        assert r.status_code == 200
        for msg in r.json().get("messages", []):
            if tag in (msg.get("Subject") or ""):
                hdrs = mailpit_client.get(f"/api/v1/message/{msg['ID']}/headers").json()
                norm_hdrs = {k.lower(): v for k, v in hdrs.items()}
                lu = " ".join(norm_hdrs.get("list-unsubscribe", []))
                m = re.search(r"/api/v1/unsubscribe/([^/?\s>]+)", lu)
                if m:
                    return m.group(1)
        return None

    unsub_token = _poll_until(
        _find_unsubscribe_token,
        timeout=25.0,
        description="Mailpit List-Unsubscribe token",
    )

    sup_before = api_client.get("/api/v1/suppression", headers=ws["headers"]).json()
    assert not any(e["email"].lower() == contact_email.lower() for e in sup_before)

    # Open /unsubscribe/{token} in browser
    page.goto(f"{WEB_BASE_URL}/unsubscribe/{unsub_token}", wait_until="networkidle")
    confirm_btn = page.get_by_role("button", name="Confirm One-Click Unsubscribe")
    if confirm_btn.is_visible():
        confirm_btn.click()

    expect(page.get_by_text("You have been unsubscribed")).to_be_visible(timeout=15000)
    expect(page.get_by_text(contact_email)).to_be_visible(timeout=15000)

    sup_after = api_client.get("/api/v1/suppression", headers=ws["headers"]).json()
    assert any(
        e["email"].lower() == contact_email.lower() and e["reason"] == "unsubscribe"
        for e in sup_after
    ), f"Expected {contact_email} in suppression list: {sup_after}"

    _assert_clean_runtime(page_errors, server_errors)
