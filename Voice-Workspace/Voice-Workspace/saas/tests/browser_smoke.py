"""Local integration test. Uses a disposable DB, generated credentials and loopback traffic only."""
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright, expect


def exercise(browser, origin, setup):
    secret = secrets.token_urlsafe(16)
    errors = []
    def page(width):
        p = browser.new_page(viewport={"width": width, "height": 880})
        p.set_default_timeout(3500)
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin+"/") else route.abort())
        p.goto(origin)
        return p

    desktop = page(1360)

    def click(p, name):
        p.get_by_role("button", name=name, exact=True).click()

    def credentials(p):
        p.get_by_label("Email").fill("operator@example.test")
        p.get_by_label("Password").fill(secret)

    def check_width(p):
        assert p.evaluate("document.querySelector('main').scrollWidth <= document.querySelector('main').clientWidth + 1")

    click(desktop, "Create an account")
    desktop.get_by_label("Your name").fill("Pilot owner")
    credentials(desktop)
    desktop.get_by_label("Setup or invitation code").fill(setup)
    click(desktop, "Create account")
    click(desktop, "Create workspace")
    desktop.get_by_label("Business name").fill("Pilot centre")
    desktop.get_by_role("dialog").get_by_role("button",name="Create workspace",exact=True).click()
    click(desktop, "AI agents")
    click(desktop, "Configure")
    desktop.get_by_label("Agent name").fill("Reception")
    click(desktop, "Save agent")
    click(desktop, "Leads")
    click(desktop, "Add lead")
    desktop.get_by_label("Contact name").fill("Demo caller")
    desktop.get_by_label("Unique contact reference").fill("demo-01")
    desktop.get_by_label("Opted in to outbound calls").check()
    desktop.get_by_label("Opted in to WhatsApp").check()
    desktop.get_by_label("Opt-in evidence").fill("Mock request")
    click(desktop, "Save lead")
    click(desktop, "Calls")
    click(desktop, "Test call")
    click(desktop, "Run simulation")
    expect(desktop.get_by_role("dialog")).to_contain_text("Marathi")
    click(desktop, "Close")
    click(desktop, "Campaigns")
    click(desktop, "New campaign")
    desktop.get_by_label("Campaign name").fill("Pilot")
    desktop.get_by_label("Demo caller").check()
    click(desktop, "Save draft")
    click(desktop, "Run 1 tests")
    click(desktop, "Confirm")
    expect(desktop.get_by_text("1 complete",exact=False)).to_be_visible()
    click(desktop, "Automations")
    desktop.get_by_role("button", name="Review", exact=True).first.click()
    click(desktop, "Simulate failure")
    expect(desktop.get_by_text("failed · 1 attempts")).to_be_visible()
    desktop.get_by_role("button", name="Review", exact=True).first.click()
    click(desktop, "Simulate delivery")
    expect(desktop.get_by_text("delivered · 2 attempts")).to_be_visible()
    click(desktop, "Billing")
    click(desktop, "Add minutes")
    click(desktop, "Create test order")
    click(desktop, "Simulate success")
    expect(desktop.get_by_role("dialog")).to_contain_text("Credit applied once")
    click(desktop, "Back to billing")
    check_width(desktop)
    click(desktop, "Settings")
    click(desktop, "Invite staff")
    desktop.get_by_label("Email").fill("staff@example.test")
    click(desktop, "Generate code")
    click(desktop, "Done")
    phone = page(375)
    credentials(phone)
    click(phone, "Sign in")
    expect(phone.get_by_role("heading",name="Overview")).to_be_visible()
    check_width(phone)
    click(phone, "All tasks")
    phone.get_by_role("dialog").get_by_role("button",name="Demo caller",exact=False).first.click()
    phone.get_by_label("Completed").check()
    click(phone, "Save task")
    expect(phone.get_by_role("heading",name="Follow-ups 1")).to_be_visible()
    click(phone, "More")
    click(phone, "Billing")
    expect(phone.get_by_text("296:58",exact=False).first).to_be_visible()
    check_width(phone)
    click(desktop, "Overview")
    click(desktop, "Refresh")
    expect(desktop.get_by_role("heading",name="Follow-ups 1")).to_be_visible()
    assert not errors, errors


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port = sock.getsockname()[1]
        sock.close()
        origin = f"http://127.0.0.1:{port}"
        setup = secrets.token_urlsafe(24)
        env = {k:v for k,v in os.environ.items() if not k.startswith("VOICE_")}
        env.update(VOICE_DB=str(Path(tmp)/"test.db"),VOICE_SETUP_CODE=setup)
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1",
                                  "--port", str(port), "--no-access-log"], env=env)
        try:
            for _ in range(80):
                try:
                    urllib.request.urlopen(origin+"/api/health",timeout=1).close()
                    break
                except OSError:
                    time.sleep(.1)
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.getenv("CHROME_BIN"))
                exercise(browser, origin, setup)
                browser.close()
                print("Desktop and phone smoke test passed")
        finally:
            server.terminate()
            server.wait(timeout=10)

