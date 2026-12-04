"""The ThunderID console steps of the demo, clicked in a browser exactly as the presenter does them.

For rehearsal checks and the end-to-end run; on stage you click these yourself (README, "Run of show").
Each function is one console step. Values the server needs (Maya's user ID, the Harbor Bank client)
are written to server/.env, as the presenter pastes them.

  console_steps.py prep        the phone connection and the Transfer Approval flow (before the talk)
  console_steps.py act2        resource server, Maya, the Claude Code client     (prints the client ID)
  console_steps.py act3        tool permissions, role, consent flow on Claude Code
  console_steps.py act4        the transfer intent and the Harbor Bank application
"""

import json
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / "server" / ".env"
CONSOLE = os.environ.get("TID_CP", "https://localhost:8195") + "/console"
PROJECT = f"{CONSOLE}/project/default"
MCP_URL = "http://localhost:8000/mcp"
CALLBACK = "http://localhost:53682/callback"
TRANSFER_SCHEMA = {
    "type": "object",
    "required": ["from_account", "to_account", "amount"],
    "properties": {
        "from_account": {"type": "string", "title": "From account", "maxLength": 20},
        "to_account": {"type": "string", "title": "To account", "maxLength": 20},
        "amount": {"type": "number", "title": "Amount (USD)", "minimum": 1, "maximum": 2000,
                   "policy": {"modification": "decrease", "modifiableBy": ["user"]}},
    },
}


def set_env(name: str, value: str) -> None:
    text = ENV_FILE.read_text()
    text = re.sub(rf"^{name}=.*$", f"{name}={value}", text, flags=re.M)
    ENV_FILE.write_text(text)


def button(page: Page, name, **kw):
    return page.get_by_role("button", name=name, **kw)


def sign_in(page: Page) -> None:
    page.goto(CONSOLE)
    page.get_by_role("textbox", name="Username").fill("admin")
    page.get_by_role("textbox", name="Password").fill(os.environ.get("ADMIN_PASSWORD", "admin"))
    button(page, "Sign In").click()
    page.wait_for_url(re.compile(r"/console/project/"), timeout=30000)


def wizard(page: Page, url: str) -> None:
    page.goto(url)
    page.wait_for_load_state("networkidle")


# ---------- before the talk ----------
def phone_connection(page: Page) -> None:
    wizard(page, f"{CONSOLE}/connections/create")
    button(page, re.compile(r"^Email provider \(SMTP\)")).click()  # a card opens the next step by itself
    page.get_by_role("textbox", name="Connection name").fill("Maya's Phone")
    button(page, "Continue").click()
    page.get_by_role("textbox", name="Host").fill("127.0.0.1")
    page.get_by_role("spinbutton", name="Port").fill("2599")
    page.get_by_role("textbox", name="From address").fill("approvals@harbor.test")
    page.get_by_role("textbox", name="Sender name").fill("Harbor Bank")
    page.get_by_role("combobox", name="STARTTLS").click()
    page.get_by_role("option", name="None").click()
    button(page, "Create connection").click()
    page.wait_for_url(re.compile(r"/connections/email-smtp/"))


def new_flow(page: Page, template: str, name: str, handle: str) -> None:
    wizard(page, f"{PROJECT}/flows/create")
    button(page, re.compile(r"^Sign-in")).click()
    button(page, "Continue").click()
    button(page, re.compile(template)).click()
    button(page, "Continue").click()
    page.get_by_role("textbox", name="Flow name").fill(name)
    page.get_by_role("textbox", name="Handle").fill(handle)
    button(page, "Create", exact=True).click()
    page.wait_for_url(re.compile(r"/flows/[0-9a-f-]{36}"))
    button(page, "Save").wait_for()
    page.wait_for_timeout(1500)


def transfer_approval_flow(page: Page) -> None:
    new_flow(page, r"^CIBA Email Notification", "Transfer Approval", "transfer-approval")
    # The template has no consent screen: drop the User Consent widget on the canvas and the builder wires it
    # in before the token is issued. That screen is where Maya sees, lowers or denies the transfer.
    page.get_by_placeholder("Search (e.g. MFA, social, consent)").fill("consent")
    widget = button(page, re.compile(r"^User Consent User Consent Prompt"))
    box = widget.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(900, 700, steps=15)
    page.mouse.move(1000, 720, steps=10)
    page.mouse.up()
    page.wait_for_timeout(1500)
    button(page, "Save").click()
    page.wait_for_timeout(2500)


# ---------- act 2 ----------
def resource_server(page: Page) -> None:
    wizard(page, f"{PROJECT}/resource-servers/create")
    button(page, re.compile(r"^MCP Model Context")).click()
    button(page, "Continue").click()
    page.get_by_role("textbox", name="MCP server name").fill("Harbor Bank MCP")
    page.get_by_role("textbox", name="Identifier").fill(MCP_URL)
    button(page, "Continue").click()
    button(page, "Create MCP server").click()
    page.wait_for_url(re.compile(r"/resource-servers/[0-9a-f-]{36}"))


def maya(page: Page) -> str:
    wizard(page, f"{PROJECT}/users/add")
    page.get_by_role("textbox", name="Username *").fill("maya")
    page.get_by_role("textbox", name="Email *").fill("maya@harbor.test")
    page.get_by_role("textbox", name="First Name").fill("Maya")
    page.get_by_role("textbox", name="Last Name").fill("Chen")
    page.get_by_role("textbox", name="Password").fill("Maya@1234")
    button(page, "Create user").click()
    page.wait_for_url(re.compile(r"/users$"))
    page.get_by_text("maya", exact=True).first.click()
    user_id = page.get_by_role("textbox", name="User ID").input_value()
    set_env("MAYA_USER_ID", user_id)
    return user_id


def claude_code_client(page: Page) -> str:
    wizard(page, f"{PROJECT}/applications/create")
    button(page, re.compile(r"^MCP client")).click()
    button(page, re.compile(r"^I'll configure it myself")).click()
    button(page, "Continue").click()
    page.get_by_role("textbox", name="Name & logo").fill("Claude Code")
    button(page, "Continue").click()
    page.get_by_role("textbox", name="http://localhost:8080/callback").fill(CALLBACK)
    button(page, "Finish").click()
    page.wait_for_url(re.compile(r"/applications/[0-9a-f-]{36}"))
    page.get_by_role("tab", name="Credentials").click()
    return page.get_by_role("textbox", name="Client ID").input_value()


# ---------- act 3 ----------
def open_row(page: Page, list_url: str, name: str) -> None:
    wizard(page, list_url)
    page.get_by_text(name, exact=True).first.click()
    page.wait_for_load_state("networkidle")


def tool_permissions(page: Page) -> None:
    open_row(page, f"{PROJECT}/resource-servers", "Harbor Bank MCP")
    page.get_by_role("heading", name="Harbor Bank MCP", level=1).wait_for()
    page.wait_for_timeout(1000)
    for name, handle, description in [("View accounts", "view_account", "See balances and recent transactions"),
                                      ("Transfer money", "transfer", "Move money out of your accounts")]:
        if page.get_by_text(name, exact=True).count():
            continue
        empty = button(page, "Add tool permission")
        if empty.count():
            empty.first.click()
        else:
            button(page, "Add", exact=True).first.click()  # the + beside CAPABILITIES
            page.get_by_role("menuitem", name="Add tool permission").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("textbox", name="Name").fill(name)
        dialog.get_by_role("textbox", name="Handle").fill(handle)
        dialog.get_by_role("textbox", name="Description").fill(description)
        dialog.get_by_role("button", name="Add", exact=True).click()
        dialog.wait_for(state="hidden")
        page.wait_for_timeout(1000)


def harbor_customer_role(page: Page) -> None:
    wizard(page, f"{PROJECT}/roles/create")
    page.get_by_role("textbox", name="Role name").fill("Harbor Customer")
    button(page, "Continue").click()
    page.get_by_role("checkbox", name="Harbor Bank MCP").check()
    button(page, "Continue").click()
    page.wait_for_url(re.compile(r"/roles$"))
    page.get_by_role("row", name=re.compile("Harbor Customer")).get_by_role("button", name="Edit").click()
    page.get_by_role("tab", name="Assignments").click()
    button(page, "Add", exact=True).click()
    dialog = page.get_by_role("dialog", name="Add assignment")
    dialog.get_by_role("row", name=re.compile(r"\bmaya\b")).get_by_role("checkbox").check()
    dialog.get_by_role("button", name="Add selected").click()
    dialog.wait_for(state="hidden")


def use_flow(page: Page, app: str, flow: str) -> None:
    open_row(page, f"{PROJECT}/applications", app)
    page.get_by_role("tab", name="Flows").click()
    page.get_by_role("combobox", name="Select an authentication flow").click()
    page.get_by_role("option", name=re.compile(rf"^{flow}")).click()
    button(page, "Save").click()
    page.wait_for_timeout(2000)


# ---------- act 4 ----------
def transfer_intent(page: Page) -> None:
    wizard(page, f"{PROJECT}/authorization-detail-types/create")
    page.get_by_role("textbox", name="Name").fill("Transfer")
    page.get_by_role("textbox", name="Type identifier").fill("transfer")
    page.get_by_role("textbox", name="Description").fill("Move money from one account to another")
    button(page, "Continue").click()
    button(page, "JSON").click()
    page.locator(".monaco-editor").first.click()
    page.keyboard.press("Meta+A")
    page.keyboard.press("Backspace")
    page.keyboard.insert_text(json.dumps(TRANSFER_SCHEMA))  # one line: the editor re-indents typed newlines
    button(page, "Composer").click()
    button(page, "Consent summary").click()
    page.get_by_role("textbox", name="Summary").fill(
        "Transfer {{amount}} USD from account {{from_account}} to account {{to_account}}")
    button(page, "Continue").click()
    button(page, "Create intent").click()
    page.wait_for_url(re.compile(r"/authorization-detail-types/[0-9a-f-]{36}"))


def harbor_bank_app(page: Page) -> tuple[str, str]:
    wizard(page, f"{PROJECT}/applications/create")
    button(page, re.compile(r"^Custom Fully customizable")).click()
    page.get_by_role("textbox", name="Name & logo").fill("Harbor Bank")
    button(page, "Finish").click()
    page.get_by_role("heading", name="Save your client secret").wait_for()
    secret = page.locator("input[type=password], input[type=text]").last.input_value()
    button(page, "Continue").click()
    page.get_by_role("tab", name="Credentials").click()
    client_id = page.get_by_role("textbox", name="Client ID").input_value()
    page.get_by_role("tab", name="Advanced").click()
    page.get_by_role("combobox", name="client_credentials").click()
    page.get_by_role("option", name=re.compile(r"^CIBA")).click()
    page.get_by_role("option", name="client_credentials").click()
    page.keyboard.press("Escape")
    button(page, "Save").click()
    page.wait_for_timeout(1500)
    page.get_by_role("tab", name="Flows").click()
    page.get_by_role("combobox", name="Select an authentication flow").click()
    page.get_by_role("option", name=re.compile(r"^Transfer Approval")).click()
    button(page, "Save").click()
    page.wait_for_timeout(1500)
    set_env("HARBOR_CLIENT_ID", client_id)
    set_env("HARBOR_CLIENT_SECRET", secret)
    return client_id, secret


STEPS = {
    "prep": [phone_connection, transfer_approval_flow],
    "act2": [resource_server, maya, claude_code_client],
    "act3": [tool_permissions, harbor_customer_role,
             lambda p: new_flow(p, r"^\+ Basic \+ Consent", "Harbor Sign-in", "harbor-signin"),
             lambda p: use_flow(p, "Claude Code", "Harbor Sign-in")],
    "act4": [transfer_intent, harbor_bank_app],
}


def human_pace() -> None:
    """For recordings: type visibly and pause around each click, so viewers can follow the console."""
    from playwright.sync_api import Locator
    if getattr(Locator, "_paced", False):
        return
    click, fill = Locator.click, Locator.fill

    def paced_click(self, *a, **kw):
        self.page.wait_for_timeout(700)
        click(self, *a, **kw)
        self.page.wait_for_timeout(900)

    def paced_fill(self, value, *a, **kw):
        if len(value) > 80:
            return fill(self, value, *a, **kw)
        fill(self, "", *a, **kw)
        self.press_sequentially(value, delay=45)
        self.page.wait_for_timeout(300)

    Locator.click, Locator.fill, Locator._paced = paced_click, paced_fill, True


def run(*stages: str, headed: bool = False, record_dir: str | None = None, slow_mo: int = 0) -> dict:
    """Run console stages. With record_dir, everything is recorded at human pace; trim_start skips the admin sign-in."""
    out = {}
    if record_dir:
        human_pace()
    viewport = {"width": 1600, "height": 900}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headed, slow_mo=slow_mo)
        extra = {"record_video_dir": record_dir, "record_video_size": viewport} if record_dir else {}
        context = browser.new_context(ignore_https_errors=True, viewport=viewport, **extra)
        page = context.new_page()
        started = time.time()
        page.set_default_timeout(20000)
        sign_in(page)  # the console keeps its session in sessionStorage, so the recording includes this; trimmed later
        page.goto(PROJECT)
        page.wait_for_load_state("networkidle")
        out["trim_start"] = round(time.time() - started, 2)
        for stage in stages:
            for step in STEPS[stage]:
                result = step(page)
                name = getattr(step, "__name__", "step")
                print(f"✅ {stage} · {name}" + (f": {result}" if result else ""), flush=True)
                if name == "claude_code_client":
                    out["claude_client_id"] = result
        page.wait_for_timeout(1500)
        if record_dir:
            out["video"] = str(page.video.path())
        context.close()
        browser.close()
    return out


if __name__ == "__main__":
    print(json.dumps(run(*(sys.argv[1:] or ["prep", "act2", "act3", "act4"]))))
