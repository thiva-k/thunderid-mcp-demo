"""Record the talk's live beats for real: Claude Code in maya/ (asciicast), the browser pages and the Data Plane
console (video), the curl 401 (text), and stills of the key screens. Writes recording/run/storyboard.json, which
recording/tools/render.py turns into clips.

Start from a prepared stage:  ./demo prepare && ./demo up   then:  verify/.venv/bin/python verify/record_run.py
Each segment carries a "beat" (rung1-read, rung2-act, restart, rung3-confirm-approve, rung3-confirm-deny,
rung4-revoke) so the deck can use one clip per live slide; "restart" is cut in the edit. Console peeks (stills and
short clips) go to recording/run/peeks/.
"""
import fcntl
import json
import os
import pty
import re
import select
import shutil
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

DEMO = Path(__file__).resolve().parent.parent
OUT = DEMO / "recording" / "run"
DP = os.environ.get("TID_DP", "https://localhost:8190")
CP = os.environ.get("TID_CP", "https://localhost:8195")
ADMIN = (os.environ.get("ADMIN_USERNAME", "admin"), os.environ.get("ADMIN_PASSWORD", "admin"))
DESK = (os.environ.get("SERVICE_DESK_USERNAME", "admin"), os.environ.get("SERVICE_DESK_PASSWORD", "admin"))
MAYA = ("maya", "Maya@1234")
AGENT_NAME = "Maya's Claude"
COLS, ROWS = 100, 30
VIEW = {"width": 1440, "height": 900}

shutil.rmtree(OUT, ignore_errors=True)
(OUT / "shots").mkdir(parents=True)
(OUT / "peeks").mkdir(parents=True)
OPENED = OUT / "opened.txt"
(OUT / "browser.sh").write_text(f'#!/bin/bash\necho "$1" >> "{OPENED}"\n')
(OUT / "browser.sh").chmod(0o755)
T0 = time.time()
CAST = open(OUT / "claude.cast", "w")
CAST.write(json.dumps({"version": 2, "width": COLS, "height": ROWS}) + "\n")
BOARD, CLIPS, LOG = [], [], open(OUT / "run.log", "w")
BEAT = "rung1-read"


def now():
    return round(time.time() - T0, 3)


def say(msg):
    print(f"[{now():7.1f}] {msg}", flush=True)
    LOG.write(f"[{now():7.1f}] {msg}\n")
    LOG.flush()


def seg(type_, caption="", **kw):
    BOARD.append({"type": type_, "beat": BEAT, "caption": caption, **kw})


def shell(cmd, out, window, caption):
    seg("shell", caption, window=window, cmd=cmd, out=out)
    say(f"$ {cmd}\n{out}")


# ---------- Claude Code in a pty ----------
class Claude:
    def __init__(self, args=(), caption="Claude Code starts in Maya's folder: only the Harbor Bank tools"):
        env = {k: v for k, v in os.environ.items()
               if not (k.startswith("CLAUDE_CODE") or k in ("CLAUDECODE", "NODE_EXTRA_CA_CERTS", "MCP_OAUTH_CALLBACK_PORT"))}
        env.update(BROWSER=str(OUT / "browser.sh"), TERM="xterm-256color", COLUMNS=str(COLS), LINES=str(ROWS))
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(DEMO / "maya")
            os.execvpe("claude", ["claude", *args], env)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
        self.buf, self.last = b"", time.time()
        t0 = now()
        self.pump(7)
        if "trust" in self.plain().lower() and "folder" in self.plain().lower():
            self.key("\x1b[B")
            self.pump(0.4)
            self.key("\r")
            self.pump(5)
        seg("claude", caption, t0=t0, t1=now(), fresh=True)

    def pump(self, t):
        end = time.time() + t
        while time.time() < end:
            r, _, _ = select.select([self.fd], [], [], 0.05)
            if r:
                try:
                    d = os.read(self.fd, 65536)
                except OSError:
                    return
                self.buf += d
                self.last = time.time()
                CAST.write(json.dumps([now(), "o", d.decode("utf-8", "replace")]) + "\n")
                CAST.flush()

    def plain(self, b=None):
        return re.sub(rb"\x1b\[[0-9;?<>=]*[A-Za-z~]|\x1b\][^\x07]*\x07|\x1b[()][A-Z0-9]|\x1b[=>]", b"",
                      self.buf if b is None else b).decode("utf-8", "replace")

    def flat(self, mark, last=800):
        return self.plain(self.buf[mark:])[-last:].replace(" ", "")

    def key(self, s):
        os.write(self.fd, s.encode())
        self.pump(0.2)

    def typed(self, s, delay=0.045):
        for ch in s:
            os.write(self.fd, ch.encode())
            self.pump(delay)

    def idle(self, min_s=3.0, idle_s=4.0, max_s=200):
        start = time.time()
        self.pump(min_s)
        while time.time() - start < max_s:
            self.pump(0.3)
            if time.time() - self.last > idle_s:
                return

    def tail(self, mark, n=6):
        lines = [l.rstrip() for l in self.plain(self.buf[mark:]).splitlines()
                 if l.strip() and not set(l.strip()) <= set("─━-│ ")]
        return "\n".join("   | " + l[:140] for l in lines[-n:])

    def wait_opened(self, contains="", seconds=40):
        for _ in range(int(seconds * 2)):
            lines = OPENED.read_text().split() if OPENED.exists() else []
            url = next((l for l in reversed(lines) if contains in l), None)
            if url:
                return url
            self.pump(0.5)
        return None

    def segments(self, t0, caption):
        cursor = t0
        for clip in sorted(CLIPS, key=lambda c: c["start"]):
            seg("claude", caption, t0=cursor, t1=clip["start"])
            seg("clip", clip["caption"], kind=clip["kind"], video=clip["video"])
            cursor = clip["end"]
        seg("claude", caption, t0=cursor, t1=now())
        CLIPS.clear()

    def mcp_authenticate(self, grant, caption):
        t0, mark = now(), len(self.buf)
        OPENED.unlink(missing_ok=True)
        self.typed("/mcp")
        self.pump(0.6)
        self.key("\r")
        self.pump(3)
        self.key("\r")  # harbor is the only project server
        self.pump(2.5)
        detail = self.flat(mark, 1500)
        opts = sorted([n for n in ("Authenticate", "Reconnect", "Viewtools", "Disable") if re.search(
            r"(?<!-)" + n if n == "Authenticate" else n, detail)], key=detail.find)
        if "Authenticate" not in opts:
            raise SystemExit(f"harbor menu has no Authenticate: {opts}\n{self.tail(mark, 12)}")
        for _ in range(opts.index("Authenticate")):
            self.key("\x1b[B")
            self.pump(0.4)
        self.pump(0.8)
        self.key("\r")
        url = self.wait_opened("53682")
        if not url:
            raise SystemExit("Claude Code did not open the sign-in page")
        browser_sign_in(url, grant, "consent-first", "Maya signs in to ThunderID; the consent screen lists only view_account")
        self.pump(4)
        for _ in range(3):
            if re.search(r"MCPserver|Viewtools", self.flat(len(self.buf) - 800)):
                self.key("\x1b")
                self.pump(1.2)
        self.pump(1.5)
        self.segments(t0, caption)
        say("/mcp authenticate\n" + self.tail(mark))

    def ask(self, text, caption, step_up_grant=None, approval=None, hold=0.0):
        t0, mark = now(), len(self.buf)
        OPENED.unlink(missing_ok=True)
        self.typed(text)
        self.pump(0.5)
        self.key("\r")
        if step_up_grant is not None:
            for _ in range(180):
                self.pump(0.5)
                if "Re-authenticatenow" in self.flat(mark, 3000):
                    break
            else:
                raise SystemExit("no step-up offer\n" + self.tail(mark, 12))
            self.pump(2.0)  # let viewers read the offer
            self.key("\r")
            url = self.wait_opened("53682")
            if not url:
                raise SystemExit("step-up did not open the browser")
            browser_sign_in(url, step_up_grant, "consent-stepup",
                            "Step-up: ThunderID's consent screen adds transfer")
            # Claude Code cancels the bank's confirmation prompt in a session that just signed in; if one still
            # shows, decline it so the beat ends the same way
            for _ in range(30):
                self.pump(0.5)
                if "AcceptDecline" in self.flat(mark, 600):
                    self.pump(1.0)
                    self.key("\x1b[C")
                    self.pump(0.4)
                    self.key("\r")
                    break
                if time.time() - self.last > 5:
                    break
        if approval is not None:
            for _ in range(180):
                self.pump(0.5)
                if "AcceptDecline" in self.flat(mark, 900):
                    break
            else:
                raise SystemExit("no confirmation prompt\n" + self.tail(mark, 12))
            self.pump(2.5)  # the prompt stays visible before Accept
            self.key("\r")
            url = self.wait_opened("request_uri")
            if not url:
                raise SystemExit("Claude Code did not open the confirmation page\n" + self.tail(mark, 12))
            browser_approve(url, approval)
        self.idle(min_s=4, idle_s=4.5)
        self.pump(1.5 + hold)
        self.segments(t0, caption)
        reply = self.plain(self.buf[mark:])
        say(f"Claude › {text}\n{self.tail(mark)}")
        return reply

    def reauth_refused(self, caption):
        """/mcp › harbor › Authenticate after the suspend: ThunderID refuses Maya's agent."""
        t0, mark = now(), len(self.buf)
        OPENED.unlink(missing_ok=True)
        self.typed("/mcp", delay=0.03)
        self.key("\r")          # Enter right away, so the slash-command list shows for the shortest time
        self.pump(2.5)
        self.key("\r")          # harbor
        self.pump(2.5)
        detail = self.flat(mark, 1500)
        opts = sorted([n for n in ("Authenticate", "Reconnect", "Viewtools", "Disable") if re.search(
            r"(?<!-)" + n if n == "Authenticate" else n, detail)], key=detail.find)
        target = "Authenticate" if "Authenticate" in opts else ("Reconnect" if "Reconnect" in opts else None)
        if target is None:
            raise SystemExit(f"harbor menu: {opts}\n{self.tail(mark, 12)}")
        for _ in range(opts.index(target)):
            self.key("\x1b[B")
            self.pump(0.4)
        self.pump(0.8)
        self.key("\r")
        url = self.wait_opened("53682", seconds=30)
        if url:
            browser_refused(url)
        self.pump(3)
        for _ in range(3):
            if re.search(r"MCPserver|Viewtools|Authenticate", self.flat(len(self.buf) - 800)):
                self.key("\x1b")
                self.pump(1.2)
        self.pump(4)            # hold the end
        self.segments(t0, caption)
        say("/mcp after suspend\n" + self.tail(mark))

    def exit(self, record=True, caption=""):
        t0 = now()
        self.typed("/exit")
        self.pump(0.4)
        self.key("\r")
        self.pump(2.5)
        if record:
            seg("claude", caption, t0=t0, t1=now())
        try:
            os.kill(self.pid, 9)
            os.waitpid(self.pid, 0)
        except OSError:
            pass


# ---------- browser pages (video) ----------
def new_context(p, sub):
    b = p.chromium.launch()
    ctx = b.new_context(ignore_https_errors=True, viewport=VIEW, record_video_dir=str(OUT / sub),
                        record_video_size=VIEW, color_scheme="dark")
    return b, ctx


def type_sign_in(page):
    page.locator("input[name=username]").wait_for(timeout=30000)
    page.wait_for_timeout(900)
    if not page.locator("input[name=username]").input_value():
        page.locator("input[name=username]").press_sequentially(MAYA[0], delay=90)
    page.wait_for_timeout(300)
    page.locator("input#password").press_sequentially(MAYA[1], delay=90)
    page.wait_for_timeout(600)
    page.locator("input#password").press("Enter")


def browser_sign_in(url, grant, shot, caption):
    with sync_playwright() as p:
        b, ctx = new_context(p, "signin")
        page = ctx.new_page()
        start = now()
        page.goto(url)
        page.locator("input[name=username]").wait_for(timeout=30000)
        page.wait_for_timeout(1200)
        if not (OUT / "shots" / "signin-page.png").exists():
            page.screenshot(path=str(OUT / "shots" / "signin-page.png"))
        type_sign_in(page)
        page.wait_for_function("() => location.port === '53682' || [...document.querySelectorAll('button')]"
                               ".some(b => b.innerText.trim() === 'Allow')", timeout=30000)
        if page.get_by_role("button", name="Allow").count():
            page.wait_for_timeout(1500)
            for box in page.locator("input[type=checkbox]").all():
                label = box.evaluate("el => el.closest('label, li, div')?.innerText || ''")
                if any(g in label for g in grant) != box.is_checked():
                    box.hover()
                    page.wait_for_timeout(400)
                    box.click()
                    page.wait_for_timeout(700)
            page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT / "shots" / f"{shot}.png"))   # toggles as Maya sets them, before Allow
            page.get_by_role("button", name="Allow").hover()
            page.wait_for_timeout(600)
            page.get_by_role("button", name="Allow").click()
        page.wait_for_timeout(2500)
        path = str(page.video.path())
        ctx.close()
        b.close()
    CLIPS.append({"kind": "signin", "start": start, "end": now(), "video": path, "caption": caption})
    say(f"browser: {caption}")


def browser_approve(url, mode):
    with sync_playwright() as p:
        b, ctx = new_context(p, "approval")
        page = ctx.new_page()
        start = now()
        page.goto(url)
        page.wait_for_timeout(1200)
        if page.locator("input#password").count():
            type_sign_in(page)
        page.get_by_role("button", name="Deny").wait_for(timeout=30000)
        page.wait_for_timeout(2500)
        page.screenshot(path=str(OUT / "shots" / f"approval-{mode}.png"))
        target = page.get_by_role("button", name="Deny" if mode == "deny" else re.compile(r"^(Allow|Approve)$"))
        target.hover()
        page.wait_for_timeout(700)
        target.click()
        page.wait_for_function("() => /Approved|Not approved/.test(document.body.innerText)", timeout=30000)
        page.wait_for_timeout(2500)
        page.screenshot(path=str(OUT / "shots" / ("approved.png" if mode != "deny" else "not-approved.png")))
        body = re.sub(r"\s+", " ", page.inner_text("body"))[:80]
        path = str(page.video.path())
        ctx.close()
        b.close()
    what = "Maya approves the exact transfer on ThunderID's page" if mode != "deny" else \
        "Maya denies it on ThunderID's page"
    CLIPS.append({"kind": "approval", "start": start, "end": now(), "video": path, "caption": what})
    say(f"browser: {what} → {body}")


def browser_refused(url):
    with sync_playwright() as p:
        b, ctx = new_context(p, "signin")
        page = ctx.new_page()
        start = now()
        page.goto(url)
        page.wait_for_timeout(4000)   # hold the refusal
        page.screenshot(path=str(OUT / "shots" / "signin-refused.png"))
        body = re.sub(r"\s+", " ", page.inner_text("body"))[:120]
        page.wait_for_timeout(1000)
        path = str(page.video.path())
        ctx.close()
        b.close()
    CLIPS.append({"kind": "signin", "start": start, "end": now(), "video": path,
                  "caption": "ThunderID refuses to sign Maya's agent in again: it is suspended"})
    say(f"browser: sign-in refused → {body}")


def console_suspend(agent_id):
    """Data Plane console as the bank's service desk: suspend Maya's agent (login trimmed from the clip)."""
    with sync_playwright() as p:
        b, ctx = new_context(p, "console")
        page = ctx.new_page()
        page.set_default_timeout(20000)
        started = time.time()
        page.goto(f"{DP}/console")
        page.locator("input[name=username]").wait_for(timeout=30000)
        page.locator("input[name=username]").fill(DESK[0])
        page.locator("input#password").fill(DESK[1])
        page.locator("input#password").press("Enter")
        page.wait_for_url(re.compile(r"/console/[a-z]+"), timeout=30000)
        page.goto(f"{DP}/console/agents")
        page.wait_for_load_state("networkidle")
        trim = round(time.time() - started, 2)
        page.wait_for_timeout(1500)
        tab = page.get_by_role("tab", name=re.compile("Personal agents"))
        if tab.count():
            tab.hover()
            page.wait_for_timeout(600)
            tab.click()
            page.wait_for_timeout(1500)
        row = page.get_by_text(AGENT_NAME, exact=True).first
        if row.count():
            row.hover()
            page.wait_for_timeout(600)
            row.click()
        else:
            page.goto(f"{DP}/console/agents/{agent_id}")
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(1800)
        actions = page.get_by_role("button", name="Actions")
        actions.hover()
        page.wait_for_timeout(700)
        actions.click()
        page.wait_for_timeout(900)
        page.get_by_role("menuitem", name=re.compile(r"^Suspend\b")).click()
        page.wait_for_timeout(1200)
        dialog = page.get_by_role("dialog")
        note = dialog.get_by_role("textbox")
        if note.count():
            note.first.press_sequentially("Access revoked at the customer's request", delay=70)
            page.wait_for_timeout(800)
        confirm = dialog.get_by_role("button", name=re.compile(r"^Suspend"))
        confirm.hover()
        page.wait_for_timeout(700)
        confirm.click()
        dialog.wait_for(state="hidden")
        page.wait_for_timeout(3000)
        page.screenshot(path=str(OUT / "shots" / "suspended.png"))
        path = str(page.video.path())
        ctx.close()
        b.close()
    seg("console", "The bank revokes Maya's agent in the ThunderID console", video=path, trim=trim)
    say("console: Maya's agent suspended")


def cli_login_refused():
    """After the suspend: `claude mcp login harbor` again; ThunderID refuses to sign the suspended agent in."""
    seg("shell", "", window="Claude terminal", cmd="claude mcp login harbor", out="")
    OPENED.unlink(missing_ok=True)
    login = Claude.__new__(Claude)
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("CLAUDE_CODE") or k in ("CLAUDECODE", "NODE_EXTRA_CA_CERTS", "MCP_OAUTH_CALLBACK_PORT"))}
    env.update(BROWSER=str(OUT / "browser.sh"), TERM="xterm-256color", COLUMNS=str(COLS), LINES=str(ROWS))
    login.pid, login.fd = pty.fork()
    if login.pid == 0:
        os.chdir(DEMO / "maya")
        os.execvpe("claude", ["claude", "mcp", "login", "harbor"], env)
    fcntl.ioctl(login.fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
    login.buf, login.last = b"", time.time()
    t0 = now()
    url = login.wait_opened("53682", seconds=30)
    login.pump(1.5)
    seg("claude", "Maya's agent tries to sign in again", t0=t0, t1=now(), fresh=True)
    if url:
        browser_refused(url)
        for clip in CLIPS:
            seg("clip", clip["caption"], kind=clip["kind"], video=clip["video"])
        CLIPS.clear()
    say("claude mcp login harbor (after suspend)\n" + login.tail(0, 4))
    try:
        os.kill(login.pid, 9)
        os.waitpid(login.pid, 0)
    except OSError:
        pass


def cli_login(grant):
    """`claude mcp login harbor` in maya/: Claude Code opens ThunderID's sign-in (captured), then stores the token."""
    seg("shell", "", window="Claude terminal", cmd="claude mcp login harbor", out="")
    OPENED.unlink(missing_ok=True)
    login = Claude.__new__(Claude)
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("CLAUDE_CODE") or k in ("CLAUDECODE", "NODE_EXTRA_CA_CERTS", "MCP_OAUTH_CALLBACK_PORT"))}
    env.update(BROWSER=str(OUT / "browser.sh"), TERM="xterm-256color", COLUMNS=str(COLS), LINES=str(ROWS))
    login.pid, login.fd = pty.fork()
    if login.pid == 0:
        os.chdir(DEMO / "maya")
        os.execvpe("claude", ["claude", "mcp", "login", "harbor"], env)
    fcntl.ioctl(login.fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
    login.buf, login.last = b"", time.time()
    t0 = now()
    url = login.wait_opened("53682", seconds=30)
    if not url:
        raise SystemExit("claude mcp login did not open the sign-in page")
    login.pump(1.5)
    seg("claude", "claude mcp login harbor: Claude Code finds ThunderID from the server's metadata", t0=t0, t1=now(),
        fresh=True)
    browser_sign_in(url, grant, "consent-first", "Maya signs in to ThunderID; the consent screen lists only view_account")
    t1 = now()
    for _ in range(40):
        login.pump(0.5)
        if re.search(r"(?i)success|authenticated|signed in", login.plain()):
            break
    login.pump(1.5)
    for clip in CLIPS:
        seg("clip", clip["caption"], kind=clip["kind"], video=clip["video"])
    CLIPS.clear()
    seg("claude", "Signed in: the token is for this server, on behalf of Maya", t0=t1, t1=now())
    say("claude mcp login harbor\n" + login.tail(0, 4))
    try:
        os.kill(login.pid, 9)
        os.waitpid(login.pid, 0)
    except OSError:
        pass


def peek(name, url_login, path_steps, shots_at):
    """A short human-paced console clip and stills (login trimmed)."""
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(ignore_https_errors=True, viewport=VIEW, record_video_dir=str(OUT / "peeks" / name),
                            record_video_size=VIEW, color_scheme="dark")
        page = ctx.new_page()
        page.set_default_timeout(20000)
        started = time.time()
        user, password, base = url_login
        page.goto(f"{base}/console")
        page.locator("input[name=username]").wait_for(timeout=30000)
        page.locator("input[name=username]").fill(user)
        page.locator("input#password").fill(password)
        page.locator("input#password").press("Enter")
        page.wait_for_url(re.compile(r"/console/[a-z]+"), timeout=30000)
        page.wait_for_load_state("networkidle")
        trim = None
        for i, step in enumerate(path_steps):
            step(page)
            page.wait_for_load_state("networkidle")
            if trim is None:
                trim = round(time.time() - started, 2)
            page.wait_for_timeout(1800)
            if i in shots_at:
                page.screenshot(path=str(OUT / "peeks" / f"{name}-{shots_at[i]}.png"))
        page.wait_for_timeout(1200)
        video = str(page.video.path())
        ctx.close()
        b.close()
    (OUT / "peeks" / f"{name}.json").write_text(json.dumps({"video": video, "trim": trim}))
    say(f"peek {name}: {video} (trim {trim}s)")


def click_text(text, role=None):
    def go(page):
        el = page.get_by_role(role, name=re.compile(text)) if role else page.get_by_text(text, exact=True).first
        el.hover()
        page.wait_for_timeout(600)
        el.click()
    return go


def open_policy(page):
    sec = page.get_by_role("button", name=re.compile("Who sets and changes it")).first
    sec.scroll_into_view_if_needed()
    sec.click()
    page.wait_for_timeout(900)
    sec.scroll_into_view_if_needed()


def goto(url):
    return lambda page: page.goto(url)


def add_step3():
    before = (DEMO / "server" / "steps" / "step2.py").read_text()
    after = (DEMO / "server" / "steps" / "step3.py").read_text()
    seg("editor", "Step 3 adds one block: before each transfer, the server asks Maya to confirm exactly that transfer",
        act=3, before=before, after=after)
    log = DEMO / "thunderid" / "server.log"
    seen = log.read_text().count("Application startup complete")
    shutil.copy(DEMO / "server" / "steps" / "step3.py", DEMO / "server" / "server.py")
    for _ in range(60):
        time.sleep(0.5)
        if log.read_text().count("Application startup complete") > seen:
            break
    else:
        raise SystemExit("the server did not reload with step 3")
    time.sleep(1)
    say("server.py: step 3 saved, server reloaded")


def balance(no):
    rows = json.loads((DEMO / "screen" / "accounts.json").read_text())
    return round(next(r["balance"] for r in rows if r["no"] == no), 2)


# ================= the beats =================
agent = dict(l.split("=", 1) for l in (DEMO / "thunderid" / "maya-agent.env").read_text().split() if "=" in l)
start_balance = balance("4821")
retries = []
TX60 = "Transfer $60 from my account 4821 to Jake's account 2231."
try:
    # console peeks first, while Maya's agent is active
    peek("dp-personal-agents", (*DESK, DP),
         [goto(f"{DP}/console/agents"), click_text("Personal agents", "tab"), click_text(AGENT_NAME)],
         {1: "list", 2: "detail"})
    peek("cp-resource-server", (*ADMIN, CP),
         [goto(f"{CP}/console/project/default/resource-servers"), click_text("Harbor Bank MCP")], {1: "tools"})
    peek("cp-intent", (*ADMIN, CP),
         [goto(f"{CP}/console/project/default/authorization-detail-types"), click_text("Transfer"),
          click_text("Schema", "tab"), click_text("Amount (USD)"), open_policy], {1: "transfer", 2: "schema", 3: "amount", 4: "policy"})

    BEAT = "rung1-read"
    curl = ("curl -si localhost:8000/mcp -H 'Content-Type: application/json' -H 'Accept: application/json, "
            "text/event-stream' -d '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/list\"}'")
    out = subprocess.run(curl, shell=True, capture_output=True, text=True).stdout
    shell(curl, "\n".join(l for l in out.splitlines() if l.lower().startswith(("http/", "www-authenticate"))),
          "No-token client", "No token: 401, and a pointer to the server's metadata")
    meta = "curl -s localhost:8000/.well-known/oauth-protected-resource/mcp | jq"
    shell(meta, subprocess.run(meta, shell=True, capture_output=True, text=True).stdout.strip(),
          "No-token client", "The metadata names ThunderID and asks for the least up front")
    cli_login(("view_account",))
    seg("shell", "", window="Claude terminal", cmd="claude", out="")
    claude = Claude()
    claude.ask("Show my account 4821.", "Maya's agent reads her balance, acting for her")

    BEAT = "rung2-act"
    claude.ask(TX60, "A transfer needs the transfer scope: 403, Claude Code steps up, and the $60 goes through",
               step_up_grant=("view_account", "transfer"))
    claude.ask("Transfer $600 from my account 4821 to Jake's account 2231.",
               "Maya meant $60 and typed $600: the scope lets that through too")
    after_step2 = balance("4821")

    BEAT = "rung3-add"
    add_step3()
    BEAT = "restart"
    claude.exit(caption="")
    shell("claude --continue", "", "Claude terminal", "")
    claude = Claude(args=("--continue",), caption="")

    BEAT = "rung3-confirm-approve"
    claude.ask(TX60, "Harbor Bank asks Maya to confirm exactly this transfer", approval="allow")
    after_approve = balance("4821")
    BEAT = "rung3-confirm-deny"
    claude.ask("Transfer $600 from my account 4821 to Jake's account 2231.", "Maya denies a transfer she didn't mean",
               approval="deny")

    BEAT = "rung4-revoke"
    console_suspend(agent.get("AGENT_ID", ""))
    claude.ask("Show my account 4821.", "Her agent's access is revoked: the next call fails", hold=4.0)
    BEAT = "restart"   # cut in the edit
    claude.exit(caption="")
    BEAT = "rung4-revoke"
    cli_login_refused()
finally:
    (OUT / "storyboard.json").write_text(json.dumps({"cols": COLS, "rows": ROWS, "segments": BOARD}, indent=1, default=str))
    end_balance = balance("4821")
    say(f"4821: start {start_balance}, after step 2 {globals().get('after_step2')} (expect 4760.18), "
        f"after step 3 approve {globals().get('after_approve')} (expect 4700.18), end {end_balance}")
    decisions = [re.sub(r"\x1b\[[0-9;]*m", "", l).strip() for l in (DEMO / "thunderid" / "server.log").read_text().splitlines()
                 if re.search(r"ALLOW|DENY|WAIT", l)]
    say("server decisions (last 12):\n  " + "\n  ".join(decisions[-12:]))
