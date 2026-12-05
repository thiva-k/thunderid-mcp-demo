"""Record the talk's live beats for real: Claude Code in maya/ (asciicast), the browser pages and the Data Plane
console (video), the curl 401 (text), and stills of the key screens. Writes recording/run/storyboard.json, which
recording/tools/render.py turns into clips.

Start from a prepared stage:  ./demo prepare && ./demo up   then:  verify/.venv/bin/python verify/record_run.py
Each segment carries a "beat" (rung1-read, rung2-act, rung3-add, restart, rung3-confirm-lower,
closing-audit) so the deck can use one clip per live slide; "restart" is cut in the edit. Console peeks (stills and
short clips) go to recording/run/peeks/. Maya's passkey on the approval page is the self-check's virtual passkey
(thunderid/selfcheck-passkey.json, registered by ./demo prepare) on a virtual authenticator standing in for Touch ID.
"""
import base64
import fcntl
import hashlib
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
import uuid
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
DPR = 2                                                                     # capture at 2x: crisp when zoomed
VIDEO = {"width": VIEW["width"] * DPR, "height": VIEW["height"] * DPR}      # videos at twice the viewport
HIDPI = f"--force-device-scale-factor={DPR}"   # the browser draws at device pixels, so its screencast frames are 2x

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
PENDING = []   # screencasts, assembled into videos after the run so encoding doesn't slow the live beats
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

    def ask(self, text, caption, step_up_grant=None, approval=None):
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
                            "Step-up: ThunderID's consent screen adds transfer, and Maya chooses how long")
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
        self.pump(1.5)
        self.segments(t0, caption)
        reply = self.plain(self.buf[mark:])
        say(f"Claude › {text}\n{self.tail(mark)}")
        return reply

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
def spki_hash() -> str:
    """ThunderID's certificate's key hash: Chromium treats that certificate as valid, which passkeys require."""
    cert = str(DEMO / "thunderid" / "thunderid.cert")
    pub = subprocess.run(["openssl", "x509", "-in", cert, "-pubkey", "-noout"], capture_output=True, check=True).stdout
    der = subprocess.run(["openssl", "pkey", "-pubin", "-outform", "der"], input=pub, capture_output=True,
                         check=True).stdout
    return base64.b64encode(hashlib.sha256(der).digest()).decode()


def add_passkey(page):
    """A virtual platform authenticator with user verification (Touch ID's stand-in) holding Maya's passkey."""
    credential = json.loads((DEMO / "thunderid" / "selfcheck-passkey.json").read_text())
    cdp = page.context.new_cdp_session(page)
    cdp.send("WebAuthn.enable", {"enableUI": False})
    authenticator = cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {
        "protocol": "ctap2", "transport": "internal", "hasResidentKey": True, "hasUserVerification": True,
        "isUserVerified": True, "automaticPresenceSimulation": True}})["authenticatorId"]
    cdp.send("WebAuthn.addCredential", {"authenticatorId": authenticator, "credential": credential})


class Screencast:
    """True 2x video. Playwright's recorder puts 1x frames in a 2x video, so record Chromium's screencast instead:
    each frame at device pixels with its timestamp, assembled at the real timing (25 fps webm) after the run."""

    def __init__(self, page, sub):
        self.video = OUT / sub / f"page@{uuid.uuid4().hex}.webm"
        self.frames_dir = self.video.with_suffix(".frames")
        self.frames_dir.mkdir(parents=True)
        self.frames, self.end = [], None
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.send("Emulation.setDeviceMetricsOverride", {**VIEW, "deviceScaleFactor": DPR, "mobile": False})
        self.cdp.on("Page.screencastFrame", self.frame)
        self.start = time.time()
        self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 95, "maxWidth": VIDEO["width"],
                                               "maxHeight": VIDEO["height"], "everyNthFrame": 1})

    def frame(self, ev):
        if self.end is not None:
            return
        path = self.frames_dir / f"{len(self.frames):05d}.jpg"
        path.write_bytes(base64.b64decode(ev["data"]))
        self.frames.append((ev["metadata"]["timestamp"] - self.start, path))
        self.cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})

    def stop(self):
        self.cdp.send("Page.stopScreencast")
        self.end = time.time() - self.start
        PENDING.append(self)
        return str(self.video)

    def assemble(self):
        seq = self.frames_dir / "seq"
        seq.mkdir()
        self.frames.sort()
        k = 0
        for n in range(round(self.end * 25)):   # every 1/25 s, the latest screencast frame at that moment
            while k + 1 < len(self.frames) and self.frames[k + 1][0] <= n / 25:
                k += 1
            (seq / f"{n:05d}.jpg").symlink_to(self.frames[k][1])
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", "25", "-i", str(seq / "%05d.jpg"), "-c:v", "libvpx-vp9",
                        "-crf", "18", "-b:v", "0", "-row-mt", "1", "-deadline", "good", "-cpu-used", "4", "-pix_fmt", "yuv420p",
                        str(self.video)], check=True)
        length = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(self.video)],
                                capture_output=True, text=True).stdout.strip()
        gaps = [b[0] - a[0] for a, b in zip(self.frames, self.frames[1:])]
        say(f"video {self.video.relative_to(OUT)}: {len(self.frames)} frames over {self.end:.2f}s, video {float(length):.2f}s, "
            f"largest gap {max(gaps, default=0):.2f}s")
        shutil.rmtree(self.frames_dir)


def new_context(p):
    b = p.chromium.launch(args=[f"--ignore-certificate-errors-spki-list={spki_hash()}", HIDPI])
    ctx = b.new_context(ignore_https_errors=True, viewport=VIEW, device_scale_factor=DPR, color_scheme="dark")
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
        b, ctx = new_context(p)
        page = ctx.new_page()
        cast = Screencast(page, "signin")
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
                if "Remember my decision" in label:   # stays ticked: Maya keeps her decision
                    continue
                if any(g in label for g in grant) != box.is_checked():
                    box.hover()
                    page.wait_for_timeout(400)
                    box.click()
                    page.wait_for_timeout(700)
            ask_again = page.get_by_role("combobox")
            if ask_again.count():   # moving money: Maya chooses how long her consent lasts, 1 hour as on stage
                ask_again.first.hover()
                page.wait_for_timeout(500)
                ask_again.first.click()
                page.wait_for_timeout(800)
                one_hour = page.get_by_role("option").filter(has_text="1 hour").first
                one_hour.hover()
                page.wait_for_timeout(500)
                one_hour.click()
                page.wait_for_timeout(1000)
            page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT / "shots" / f"{shot}.png"))   # toggles as Maya sets them, before Allow
            page.get_by_role("button", name="Allow").hover()
            page.wait_for_timeout(600)
            page.get_by_role("button", name="Allow").click()
        page.wait_for_timeout(2500)
        path = cast.stop()
        ctx.close()
        b.close()
    CLIPS.append({"kind": "signin", "start": start, "end": now(), "video": path, "caption": caption})
    say(f"browser: {caption}")


def browser_approve(url, mode):
    with sync_playwright() as p:
        b, ctx = new_context(p)
        page = ctx.new_page()
        cast = Screencast(page, "approval")
        add_passkey(page)
        start = now()
        page.goto(url)
        use_passkey = page.get_by_role("button", name="Use passkey")
        use_passkey.wait_for(timeout=30000)
        page.wait_for_timeout(1500)
        if not (OUT / "shots" / "approval-passkey.png").exists():
            page.screenshot(path=str(OUT / "shots" / "approval-passkey.png"))
        use_passkey.hover()
        page.wait_for_timeout(700)
        use_passkey.click()   # the virtual authenticator answers as Touch ID would
        page.get_by_role("button", name="Deny").wait_for(timeout=30000)
        page.wait_for_timeout(2500)
        if mode == "lower":   # Maya fixes the typo: ThunderID lets her lower the amount, never raise it
            page.screenshot(path=str(OUT / "shots" / "approval-asked.png"))
            amount = page.locator("input[type=number]")
            amount.hover()
            page.wait_for_timeout(600)
            amount.click(click_count=3)
            page.wait_for_timeout(300)
            amount.press_sequentially("60", delay=220)
            page.wait_for_timeout(1800)
        page.screenshot(path=str(OUT / "shots" / f"approval-{mode}.png"))
        target = page.get_by_role("button", name="Deny" if mode == "deny" else re.compile(r"^(Allow|Approve)$"))
        target.hover()
        page.wait_for_timeout(700)
        target.click()
        page.wait_for_function("() => /Approved|Not approved/.test(document.body.innerText)", timeout=30000)
        page.wait_for_timeout(2500)
        page.screenshot(path=str(OUT / "shots" / ("approved.png" if mode != "deny" else "not-approved.png")))
        body = re.sub(r"\s+", " ", page.inner_text("body"))[:80]
        path = cast.stop()
        ctx.close()
        b.close()
    what = {"deny": "Maya denies it on ThunderID's page",
            "lower": "Maya lowers it to $60 and approves on ThunderID's page"}.get(mode, "Maya approves the exact transfer on ThunderID's page")
    CLIPS.append({"kind": "approval", "start": start, "end": now(), "video": path, "caption": what})
    say(f"browser: {what} → {body}")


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
        b = p.chromium.launch(args=[HIDPI])
        ctx = b.new_context(ignore_https_errors=True, viewport=VIEW, device_scale_factor=DPR, color_scheme="dark")
        page = ctx.new_page()
        page.set_default_timeout(20000)
        cast = Screencast(page, f"peeks/{name}")
        started = cast.start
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
                page.screenshot(path=str(OUT / "peeks" / f"{name}-{shots_at[i]}-full.png"), full_page=True)
        page.wait_for_timeout(1200)
        video = cast.stop()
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


def bank_still(name, wait=2.5):
    """A still of the bank screen (http://localhost:8001): balances, the check pill and the decision lines."""
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport=VIEW, device_scale_factor=DPR, color_scheme="dark")
        page.goto("http://localhost:8001/")
        page.wait_for_timeout(int(wait * 1000))   # the screen polls the bank's state
        page.screenshot(path=str(OUT / "shots" / f"{name}.png"))
        text = re.sub(r"\s+", " ", page.inner_text("body"))[:240]
        b.close()
    say(f"bank screen {name}: {text}")


def balance(no):
    rows = json.loads((DEMO / "screen" / "accounts.json").read_text())
    return round(next(r["balance"] for r in rows if r["no"] == no), 2)


# ================= the beats =================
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
    bank_still("bank-step1")

    BEAT = "rung2-act"
    claude.ask(TX60, "A transfer needs the transfer scope: 403, Claude Code steps up, and the $60 goes through",
               step_up_grant=("view_account", "transfer"))
    claude.ask("Transfer $600 from my account 4821 to Jake's account 2231.",
               "Maya meant $60 and typed $600: the scope lets that through too")
    after_step2 = balance("4821")
    bank_still("bank-step2")

    BEAT = "rung3-add"
    add_step3()
    bank_still("bank-step3-pill")
    BEAT = "restart"
    claude.exit(caption="")
    shell("claude --continue", "", "Claude terminal", "")
    claude = Claude(args=("--continue",), caption="")

    BEAT = "rung3-confirm-lower"
    claude.ask("Transfer $600 from my account 4821 to Jake's account 2231.", "The same $600 typo: Maya lowers it to $60",
               approval="lower")
    after_approve = balance("4821")
    bank_still("bank-step3")

    BEAT = "closing-audit"
    claude.exit(caption="")
    audit = subprocess.run(["./demo", "audit"], cwd=DEMO, capture_output=True, text=True).stdout.strip()
    shell("./demo audit", audit, "Backstage terminal",
          "The audit trail: ThunderID's events beside Harbor Bank's decisions")
finally:
    (OUT / "storyboard.json").write_text(json.dumps({"cols": COLS, "rows": ROWS, "segments": BOARD}, indent=1, default=str))
    end_balance = balance("4821")
    say(f"4821: start {start_balance}, after step 2 {globals().get('after_step2')} (expect 4760.18), "
        f"after step 3 lowered to $60 {globals().get('after_approve')} (expect 4700.18), end {end_balance}")
    decisions = [re.sub(r"\x1b\[[0-9;]*m", "", l).strip() for l in (DEMO / "thunderid" / "server.log").read_text().splitlines()
                 if re.search(r"ALLOW|DENY|WAIT", l)]
    say("server decisions (last 12):\n  " + "\n  ".join(decisions[-12:]))
    for cast in PENDING:
        cast.assemble()
