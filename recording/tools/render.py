"""Turn a recorded run (storyboard.json + claude.cast + clips) into edited video.

  render.py [RUN_DIR] [--edit EDIT.json] [--out VIDEO] [--clips DIR] [--no-video] [--no-clips]

RUN_DIR defaults to recording/run; EDIT.json (default tools/edit-rungs.json) maps the run's beats to steps: chip
labels, title cards, captions (a short script per beat, keyed to what happens on screen), cuts, console peeks and
clip names. Outputs: one clip per beat (clips_dir/<name>.mp4, for the slides) and the full video, by default under
recording/. Every segment is drawn by stage.html and screenshotted at 15 fps; segments are joined with hard cuts
(fades to the navy background happen inside a segment, next to title cards).

Speed: nothing plays faster than EDIT["speed"] (default 1.5x): typing, UI actions, browser clips, sign-in. A segment may
set its own "speed" (in the storyboard, or in EDIT["speed_overrides"] as {beat, kind?, speed, uncapped?}); it is still
capped by the global value unless it says "uncapped": true. Long waits (Claude thinking, a page sitting idle) are never
sped up: they are trimmed, keeping ~0.7 s of the start and ~0.6 s of the end, with a quick dissolve over the jump.

The terminal is replayed from the raw cast at the recorded size; masks and highlights are applied to the rendered
rows, never to the stream. Browser and console recordings are re-timed (waits cut, typing sped up) and framed on the
component that matters (consent card, approval card, Suspend dialog, Suspended banner), see plan_*.
"""
import argparse, json, math, re, shutil, subprocess
from pathlib import Path
from playwright.sync_api import sync_playwright

TOOLS = Path(__file__).resolve().parent
ap = argparse.ArgumentParser()
ap.add_argument("run", nargs="?", default=str(TOOLS.parent / "run"))
ap.add_argument("--edit", default=str(TOOLS / "edit-rungs.json"))
ap.add_argument("--out")
ap.add_argument("--clips")
ap.add_argument("--no-video", action="store_true")
ap.add_argument("--no-clips", action="store_true")
ap.add_argument("--dpr", type=float, default=1.0, help="screenshot scale: 1 = 1920x1080, 1.3333 = 2560x1440")
A = ap.parse_args()
EDIT = json.loads(Path(A.edit).read_text())
RUN = Path(A.run).resolve()
OUT = Path(A.out).resolve() if A.out else TOOLS.parent / EDIT.get("video", "harbor-bank-demo.mp4")
CLIPS = Path(A.clips).resolve() if A.clips else TOOLS.parent / EDIT.get("clips_dir", "clips")
WORK = RUN / f"render-{EDIT.get('name', 'video')}{'' if A.dpr == 1 else f'-{A.dpr:g}x'}"
shutil.rmtree(WORK, ignore_errors=True); WORK.mkdir()
PLAYBACK = float(EDIT.get("playback", 1.0))   # the whole edit plays at this rate; below 1 slows every segment evenly
CHAPTER_OF = {beat: ch for ch in EDIT["chapters"] for beat in ch["beats"]}
EXCLUDE = set(EDIT.get("exclude_beats", []))
FPS = 15
NAVY = "0x050A1C"
X264 = ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-r", "30", "-an"]

# Framing regions, as fractions of a 1440x900 page: [x, y, w, h]. Cropped on component edges; logos either whole or out.
WIDE = [0.12, 0.17, 0.76, 0.62]           # ThunderID logo + the card on the right (sign-in form)
CONSENT = [0.535, 0.235, 0.33, 0.505]     # consent card ("Review access")
CONSENT_MORE = [0.535, 0.17, 0.33, 0.66]  # step-up consent card: transfer, Remember my decision, Ask me again
APPROVAL = [0.535, 0.185, 0.33, 0.635]    # Harbor Bank's approval card ("Confirm this transfer")
AUTH_OK = [0.25, 0.30, 0.50, 0.30]        # Claude Code's "Authentication successful" page, centred
BANK_RESULT = [0.01, 0.025, 0.44, 0.14]   # Harbor Bank's result page message (top left)
REFUSED = [0.30, 0.70, 0.40, 0.15]
PASSKEY_ZOOM = 0.8                        # seconds to zoom from the whole page into a card that opens a page
PASSKEY = [0.46, 0.17, 0.48, 0.40]        # ThunderID's "Confirm it's you" passkey card        # ThunderID's "Oops, that didn't work" message
AGENT = [0.20, 0.08, 0.78, 0.60]          # console: agent header, Actions, Access mode card
DIALOG = [0.30, 0.27, 0.40, 0.46]         # console: Suspend agent dialog
SUSPENDED = [0.205, 0.125, 0.76, 0.65]    # console: Suspended banner, agent header and Access mode card
SUSPEND_BTN = [0.582, 0.614, 0.07, 0.05]
BANNER = [0.215, 0.14, 0.743, 0.112]
DEFAULT_HL = {   # (rung, segment type) -> the line to box in the terminal
    ("rung1", "shell"): r"HTTP/1\.1 401|authorization_servers",
    ("rung1", "claude"): r"Authenticated with|Everyday account",
    ("rung2", "claude"): r"needs additional permissions|I sent",
    ("rung3", "claude"): r"needs your approval|I sent|didn't (complete|make)",
    ("rung4", "claude"): r"sign ?in again",
    ("closing", "shell"): r"ALLOW .*\$600|DENY .*\$600",
}
LOC = {"Stranger": "No-token client", "No-token client": "No-token client", "Backstage terminal": "Audit trail", "Claude terminal": "Maya's terminal", "claude": "Maya's terminal · Claude Code",
       "signin": "Browser · ThunderID", "approval": "Browser · ThunderID", "console": "ThunderID · Data Plane console",
       **EDIT.get("locations", {})}


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args], check=True)


def duration(path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout.strip()
    return float(out) if out and out != "N/A" else 0.0


def changes(video, crop, thr) -> list[float]:
    """Times where the picture (or the cropped part of it) changes noticeably, clustered within 0.3 s."""
    err = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(video), "-vf",
                          f"{crop + ',' if crop else ''}select='gt(scene,{thr})',showinfo", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    out = []
    for t in (float(x) for x in re.findall(r"pts_time:([\d.]+)", err)):
        if not out or t - out[-1] > 0.3:
            out.append(t)
    return out


def luma(video) -> list[tuple[float, float]]:
    """Average brightness per frame (10 fps)."""
    err = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(video), "-vf",
                          "fps=10,scale=160:-1,signalstats,metadata=print:key=lavfi.signalstats.YAVG", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    ts = [float(x) for x in re.findall(r"pts_time:([\d.]+)", err)]
    ys = [float(x) for x in re.findall(r"YAVG=([\d.]+)", err)]
    return list(zip(ts, ys))


def plain(text):
    """Visible text of a cast chunk, cursor moves read as spaces."""
    return re.sub(r"\x1b\[\d*[CG]", " ", re.sub(r"\x1b\[[0-9;?]*[A-BD-FH-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][0-9A-B]", "", text))


def squash(text):
    return re.sub(r"\s+", "", text)


def loose(regex):
    """The regex with its spaces made optional: Claude Code draws spaces as cursor moves."""
    return re.compile(re.sub(r" \?| \+| \*| ", "", regex), re.I)


# ---------- read the run ----------
board = json.loads((RUN / "storyboard.json").read_text())
lines = (RUN / "claude.cast").read_text().splitlines() if (RUN / "claude.cast").exists() else ["{}"]
HEAD = json.loads(lines[0])
COLS, ROWS = HEAD.get("width", board.get("cols", 100)), HEAD.get("height", board.get("rows", 30))
cast = [e for e in (json.loads(l) for l in lines[1:] if l) if e[1] == "o" and e[2]]


def repair(ev):
    """The recorder decoded each chunk on its own, so a character split across two chunks became U+FFFD on both
    sides (one cell too many, and every later column on that row shifts). Put the character back: the one that
    precedes the same following text elsewhere in the stream, else the box-drawing rule it almost always is."""
    flat = squash(plain("".join(e[2] for e in ev)))
    for i in range(len(ev) - 1):
        a, b = ev[i][2], ev[i + 1][2]
        if not (a.endswith("\ufffd") and b.startswith("\ufffd")):
            continue
        after, before = squash(plain(b.lstrip("\ufffd")))[:10], squash(plain(a.rstrip("\ufffd")))
        m = re.search(r"([^\ufffd\s─])" + re.escape(after), flat) if after and not after.startswith("─") else None
        ch = m.group(1) if m and not before.endswith("─") else "─"
        ev[i][2], ev[i + 1][2] = a.rstrip("\ufffd") + ch, b.lstrip("\ufffd")
    return ev


cast = repair(cast)
TIMES = [e[0] for e in cast]


def first_at_or_after(t):
    lo, hi = 0, len(TIMES)
    while lo < hi:
        mid = (lo + hi) // 2
        lo, hi = (mid + 1, hi) if TIMES[mid] < t else (lo, mid)
    return lo


# Never show Claude Code's slash-command menu (it lists the presenter's own commands and skills) or what follows it:
# hide from just before the menu opens until the harbor sign-in step, or the segment's end.
def is_slash_menu(text):
    return len(re.findall(r"(?:^|[\s❯])/[a-z][\w:-]{2,}", re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", " ", text))) >= 3


HIDE_UNTIL = re.compile(r"Authenticatewithharbor|Signedinandconnected")
seg_ends = sorted((s["t0"], s["t1"]) for s in board["segments"] if s["type"] == "claude")
hidden = []
for k, e in enumerate(cast):
    if (hidden and hidden[-1][0] <= e[0] < hidden[-1][1]) or not is_slash_menu(e[2]):
        continue
    end = next((t1 for t0, t1 in seg_ends if t0 <= e[0] < t1), e[0] + 30)
    end = next((f[0] for f in cast[k + 1:] if f[0] < end and HIDE_UNTIL.search(squash(plain(f[2])))), end)
    hidden.append([e[0] - 0.01, end])
print("hidden terminal windows:", [[round(a, 2), round(b, 2)] for a, b in hidden], flush=True)
is_hidden = lambda t: any(a <= t < b for a, b in hidden)

SPIN_ON = re.compile(r"[A-Z][a-z]+…")
SPIN_OFF = re.compile(r"for\d+s·done|done\d+:\d+|wantstoopenaURL|needsadditionalpermissions|Re-authenticate|Authenticated")


LEAD_IN, LEAD_OUT = 0.7, 0.6   # what is kept of a trimmed wait


def pace(i0, i1, t0, cap=1.5):
    """Output clock for cast events i0..i1, never faster than `cap`: typing plays at `cap`; a gap with no output is cut
    to 0.6 s (the screen does not change); a long spinner wait keeps LEAD_IN of its start and LEAD_OUT of its end and
    jumps over the middle. Hidden events land on the next visible frame. Returns (clocks, end, jump times)."""
    spans, start = [], None
    for i in range(i0, i1):
        p = squash(plain(cast[i][2]))
        if start is None and SPIN_ON.search(p) and not SPIN_OFF.search(p):
            start = cast[i][0]
        elif start is not None and SPIN_OFF.search(p):
            spans.append((start, cast[i][0])); start = None
    if start is not None and i1 > i0:
        spans.append((start, cast[i1 - 1][0]))
    cuts = [(a + LEAD_IN, b - LEAD_OUT) for a, b in spans if b - a > LEAD_IN + LEAD_OUT + 0.4]
    clocks, clock, prev, pend, jumps, jumping = [], 0.0, t0, [], [], False
    for i in range(i0, i1):
        e = cast[i]
        if any(x < e[0] < y for x, y in cuts):      # inside a trimmed wait: written with the first frame after it
            pend.append(i); clocks.append(None); prev = e[0]; jumping = True; continue
        if is_hidden(e[0]):
            pend.append(i); clocks.append(None); prev = e[0]; continue
        p = squash(plain(e[2]))
        gap = min(0.6, max(0.0, e[0] - prev))
        spinning = any(a <= e[0] <= b for a, b in spans)
        if len(p) == 1 and len(e[2]) < 140 and not spinning:
            gap /= cap                               # typing
        if jumping:
            clock += 1 / FPS; jumps.append(clock); jumping = False
        else:
            clock += 0 if pend else gap
        for j in pend:
            clocks[j - i0] = clock
        pend = []
        clocks.append(clock); prev = e[0]
    last = max([c for c in clocks if c is not None], default=0.0)
    return [c if c is not None else 1e9 for c in clocks], last, jumps


def cap_for(seg):
    """The speed limit for a segment: the global "speed", or the segment's own (capped unless it says uncapped)."""
    base = float(EDIT.get("speed", 1.5))
    rule = next((r for r in EDIT.get("speed_overrides", []) if r.get("beat") == seg.get("beat")
                 and r.get("kind") in (None, seg.get("kind") or seg.get("type"))), None)
    own = seg.get("speed", rule.get("speed") if rule else None)
    if own is None:
        return base
    return float(own) if (seg.get("speed_uncapped") or (rule or {}).get("uncapped")) else min(float(own), base)


def match_time(i0, i1, clocks, regex, start=0):
    """Clock time at which regex first shows up in the stream of events i0..i1 (from event offset start)."""
    rx, acc = loose(regex), ""
    for k in range(start, i1 - i0):
        acc = (acc + squash(plain(cast[i0 + k][2])))[-6000:]
        if rx.search(acc):
            return clocks[k], k
    return None, None


# ---------- media: re-time and frame ----------
def build_frames(pieces):
    """pieces: [(src_from, src_to, speed)] -> (source times of each 15 fps output frame, src->output time map)."""
    src, starts, out, jumps = [], [], 0.0, []
    for piece in pieces:
        if piece == "jump":   # a trimmed stretch: the next piece starts with a quick dissolve
            jumps.append(out); continue
        a, b, sp = piece[:3]
        starts.append((a, b, sp, out))
        if sp == 0:   # (t, t, 0, seconds): hold frame t, e.g. under an inserted illustration
            n = int(round(piece[3] * FPS))
            src += [a] * n
        else:
            n = max(1, int(round((b - a) / sp * FPS)))
            src += [a + k / FPS * sp for k in range(n)]
        out += n / FPS
    def to_out(t):
        for a, b, sp, o in starts:
            if sp and t <= b:
                return o + max(0.0, t - a) / sp
        return out
    to_out.jumps = jumps
    return src, to_out


def extract(video, src_times, idx):
    """Frames at the given source times (from one 15 fps pass over the needed stretch)."""
    out = WORK / f"m{idx:03d}"; out.mkdir()
    a, b = min(src_times), max(src_times) + 0.2
    ffmpeg("-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", str(video), "-vf", "fps=15", "-q:v", "2", str(out / "%05d.jpg"))
    n = len(list(out.glob("*.jpg")))
    w, h = map(int, subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                    "stream=width,height", "-of", "csv=p=0", str(out / "00001.jpg")],
                                   capture_output=True, text=True).stdout.strip().split(","))
    frames = [min(n, max(1, int(round((t - a) * FPS)) + 1)) for t in src_times]
    return {"dir": out.as_uri(), "frames": frames, "w": w, "h": h}


_normal = {}


def normalize(video):
    """Some 2x recordings draw the page at 1x in the top-left quarter of the frame (grey padding around it) in most
    frames and full-size in a few. Rebuild such a video so every frame shows the whole page at one consistent sharpness:
    quarter frames are scaled up, the occasional full-size frame is matched to them (no sharpness flicker)."""
    video = str(video)
    if video in _normal:
        return _normal[video]
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate",
                            "-of", "csv=p=0", video], capture_output=True, text=True).stdout.strip().split(",")
    w, h, (num, den) = int(probe[0]), int(probe[1]), probe[2].split("/")
    fps = float(num) / float(den or 1)
    err = subprocess.run(["ffmpeg", "-hide_banner", "-i", video, "-fps_mode", "passthrough", "-vf",
                          "crop=iw/2:ih/2:iw/2:ih/2,signalstats,metadata=print", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    lo = [int(x) for x in re.findall(r"YMIN=(\d+)", err)]
    hi = [int(x) for x in re.findall(r"YMAX=(\d+)", err)]
    quarter = [a >= 110 and b <= 140 for a, b in zip(lo, hi)]   # flat mid-grey: padding, the page is in the top-left
    if not any(quarter):
        _normal[video] = video
        return video
    d = WORK / f"norm{len(_normal):02d}"; (d / "q").mkdir(parents=True); (d / "f").mkdir()
    ffmpeg("-i", video, "-fps_mode", "passthrough", "-vf", f"crop=iw/2:ih/2:0:0,scale={w}:{h}:flags=lanczos", "-q:v", "2", str(d / "q" / "%05d.jpg"))
    ffmpeg("-i", video, "-fps_mode", "passthrough", "-vf", f"scale=iw/2:ih/2:flags=lanczos,scale={w}:{h}:flags=lanczos", "-q:v", "2", str(d / "f" / "%05d.jpg"))
    n = min(len(quarter), len(list((d / "q").glob("*.jpg"))), len(list((d / "f").glob("*.jpg"))))
    lst = d / "list.txt"
    lst.write_text("".join(f"file '{d / ('q' if quarter[k] else 'f') / f'{k + 1:05d}.jpg'}'\nduration {1 / fps:.5f}\n" for k in range(n)))
    out = d / "normal.mp4"
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(lst), "-fps_mode", "cfr", "-r", f"{fps:g}", "-c:v", "libx264", "-crf", "12",
           "-preset", "fast", "-pix_fmt", "yuv420p", str(out))
    shutil.rmtree(d / "q"); shutil.rmtree(d / "f")
    print(f"normalized {Path(video).name}: {sum(quarter[:n])} of {n} frames had the page in a quarter of the frame", flush=True)
    _normal[video] = str(out)
    return str(out)


def card_events(video, trim):
    """(consent/approval card appears, result page appears) from changes inside the card area."""
    c = [t for t in changes(video, "crop=iw*0.36:ih*0.6:iw*0.55:ih*0.12", 0.02) if t >= max(1.0, trim)]
    if not c:
        return None, None
    tc = c[0]
    return tc, next((t for t in reversed(c) if t > tc + 1.5), None)


def plan_browser(seg, first):
    """Sign-in / approval page: the form once (first sign-in), later straight to the card; the card framed tight;
    the page it ends on (Claude Code's or the bank's) for 0.9 s, cropped to its message."""
    video, trim, approval = seg["video"], seg.get("trim", 0), seg.get("kind") == "approval"
    cap = cap_for(seg)
    tc, tr = card_events(video, trim)
    end = duration(video) - 0.3
    if tc is None:   # nothing to sign in to: the page is a message (sign-in refused), shown cropped to it
        pieces = [(max(trim, 0.9), min(end, max(trim, 0.9) + 2.8), 1.0)]
        return pieces, [{"t": 0, "region": REFUSED}], [], [[0, LOC[seg["kind"]]]], {}
    tr = tr or min(end, tc + 5)
    hold_end = min(tr, tc + (EDIT.get("approval_hold", 4.5) if approval else 4.0 if first else EDIT.get("stepup_hold", 4.0)))   # step-up: Maya also picks how long
    lead = EDIT.get("approval_lead") if approval else None
    touch = EDIT.get("approval_touch") if lead == "passkey" else None
    if lead == "passkey":     # ThunderID's "Confirm it's you" page comes before the transfer card
        tz = tc - 0.15        # "Use passkey" was clicked; the transfer card has not appeared yet
        pieces = [(max(trim + 0.6, tc - 1.6 - PASSKEY_ZOOM), tz, 1.0)]   # extra time on the page for the zoom
        if touch:             # the fingerprint step, illustrated over the held page (swap point for a real recording)
            pieces.append((tz, tz, 0, touch.get("dur", 1.3)))
        pieces.append((tc, hold_end, 1.0))
    else:
        pieces = [(trim + 0.4, tc, cap), (tc, hold_end, 1.0)] if first and not approval else [(tc + 0.1, hold_end, 1.0)]
    rest = tr - hold_end
    if rest > 0.9:            # the page sits idle: keep the last moments (the click), trim the wait
        pieces += ["jump", (tr - LEAD_OUT, tr, 1.0)]
    elif rest > 0.05:
        pieces.append((hold_end, tr, min(cap, max(1.0, rest / 0.6))))
    settle = 0.0 if approval else 0.5   # Claude Code's page draws its check mark first
    pieces.append((tr + settle, min(end, tr + settle + 0.9), 1.0))
    src, to_out = build_frames(pieces)
    card = APPROVAL if approval else (CONSENT if first else CONSENT_MORE)
    o_c, o_r = to_out(tc), to_out(tr)
    jumps = to_out.jumps
    if lead == "passkey":
        keys = [{"t": 0, "region": WIDE}, {"t": PASSKEY_ZOOM, "region": PASSKEY, "ease": 0.7},   # from the whole page into the card
                {"t": o_c + 0.05, "region": card, "ease": 0.5}]
    elif first:   # one of the few zooms: from the wider view into the card as it appears
        keys = [{"t": 0, "region": WIDE}, {"t": o_c + (0.5 if approval else 0.15), "region": card, "ease": 0.7}]
    else:         # a later page (the step-up consent): open on the whole page, then zoom into the card
        keys = [{"t": 0, "region": WIDE}, {"t": PASSKEY_ZOOM, "region": card, "ease": 0.7}]
    keys.append({"t": o_r, "region": BANK_RESULT if approval else AUTH_OK})
    locs = [[0, LOC[seg["kind"]]], [o_r, "Browser · Harbor Bank" if approval else "Browser · Claude Code"]]
    info = {"result": o_r, "card": o_c, "src": src, "jumps": jumps}
    if touch:
        t0 = to_out(tz)
        info["overlay"] = {"kind": "touchid", "t0": t0, "t1": t0 + touch.get("dur", 1.3)}
    return pieces, keys, [], locs, info


def plan_console(seg):
    """Suspend in the console: the agent page, the Suspend dialog (typing sped up), then the Suspended banner."""
    video, trim = seg["video"], seg.get("trim", 0)
    end = duration(video) - 0.3
    series = [(t, y) for t, y in luma(video) if t > trim + 0.5]
    med = sorted(y for _, y in series)[len(series) // 2] if series else 0
    runs, run = [], []
    for t, y in series:                    # the dialog's backdrop darkens the whole page
        if y < 0.8 * med and (not run or t - run[-1] <= 0.35):
            run.append(t)
        elif y < 0.8 * med:
            runs.append(run); run = [t]
    runs = [r for r in runs + [run] if len(r) >= 5]
    if not runs:
        pieces = [(trim + 0.7, end, 1.0)]
        src, _ = build_frames(pieces)
        return pieces, [{"t": 0, "region": AGENT}], [], [[0, LOC["console"]]], {"src": src}
    longest = max(runs, key=len)
    td, tb = longest[0], longest[-1] + 0.1
    c = [t for t in changes(video, "", 0.015) if trim + 0.5 < t < td - 0.5]
    tdet = c[-1] if c else max(trim + 0.7, td - 2.0)
    cap = cap_for(seg)
    dialog = [(td, tb, max(1.0, min(cap, (tb - td) / 2.2)))] if (tb - td) / cap <= 2.6 else \
        [(td, td + 1.2, cap), "jump", (tb - 1.0, tb, cap)]
    pieces = [(max(tdet + 0.3, td - 1.8), td, 1.0), *dialog, (tb, min(end, tb + 2.4), 1.0)]
    src, to_out = build_frames(pieces)
    o_d, o_b = to_out(td), to_out(tb)
    keys = [{"t": 0, "region": AGENT}, {"t": o_d + 0.1, "region": DIALOG, "ease": 0.6},
            {"t": o_b + 0.1, "region": SUSPENDED, "ease": 0.6}]
    boxes = [{"t0": o_d + 0.8, "t1": o_b, "rect": SUSPEND_BTN}, {"t0": o_b + 0.7, "t1": 1e9, "rect": BANNER}]
    return pieces, keys, boxes, [[0, LOC["console"]]], {"src": src, "result": o_b, "jumps": to_out.jumps}


def anchor(expr, c, end):
    """'c-1+0.4' = last scene change + 0.4 s; plain numbers are seconds; 'end' = end of the video."""
    if isinstance(expr, (int, float)):
        return float(expr)
    if expr == "end":
        return end
    m = re.fullmatch(r"c(-?\d+)([+-][\d.]+)?", expr)
    return c[int(m.group(1))] + float(m.group(2) or 0)


def plan_peek(seg):
    video = seg["video"]
    c = [t for t in changes(video, "", 0.015) if t > seg.get("trim", 0)]
    end = duration(video) - 0.3
    a, b = anchor(seg["from"], c, end), min(end, anchor(seg["to"], c, end))
    pieces = [(a, b, 1.0)]
    src, to_out = build_frames(pieces)
    keys = [{"t": max(0.0, to_out(anchor(k["at"], c, end))), "region": k["region"], **({"ease": k["ease"]} if k.get("ease") else {})}
            for k in seg["keys"]]
    keys[0]["t"] = 0
    boxes = [{"t0": to_out(anchor(x["from"], c, end)), "t1": to_out(anchor(x["to"], c, end)) if x.get("to") else 1e9,
              "rect": x["rect"]} for x in seg.get("boxes", [])]
    return pieces, keys, boxes, [[0, seg.get("loc", LOC["console"])]], {"src": src}


# ---------- the edit: which segments, in what order, with what words ----------
def rung(beat):
    return (beat or "").split("-")[0]


def skip_interstitial(seg, nxt):
    """'$ claude' / '$ claude --continue' shells are cut; a command whose output follows is folded into that shot."""
    if seg["type"] != "shell" or seg.get("out"):
        return False
    return bool(re.fullmatch(r"claude( --\S+.*)?", seg["cmd"])) or (nxt is not None and nxt["type"] == "claude" and nxt.get("fresh"))


segs = board["segments"]
order, pending_prompt = [], None
for n, seg in enumerate(segs):
    nxt = segs[n + 1] if n + 1 < len(segs) else None
    if seg["type"] in ("card", "peek") or seg.get("kind") == "peek":
        continue
    beat = seg.get("beat")
    cut = beat in EXCLUDE or (beat and beat not in CHAPTER_OF) or (not beat and EDIT.get("skip_unmapped"))
    if not cut and skip_interstitial(seg, nxt):
        if not re.fullmatch(r"claude( --\S+.*)?", seg["cmd"]):
            pending_prompt = seg["cmd"]
        elif nxt is not None and nxt["type"] == "claude" and nxt.get("fresh"):
            pending_prompt = "startup"     # Claude Code starting: its banner screen is not shown
        cut = True
    if seg.get("video") and not cut:
        seg = {**seg, "video": normalize(seg["video"])}
    if seg["type"] == "claude":
        seg = {**seg, "i0": first_at_or_after(seg["t0"]), "i1": first_at_or_after(seg["t1"])}
        seg["fresh_at"] = seg["i0"]
        if not any(not is_hidden(cast[k][0]) and len(squash(plain(cast[k][2]))) > 3 for k in range(seg["i0"], seg["i1"])):
            cut = True
        if pending_prompt == "startup":
            kb = next((k for k in range(seg["i0"], seg["i1"]) if "ClaudeCodev" in squash(plain(cast[k][2]))), None)
            if kb is not None:
                while kb + 1 < seg["i1"] and cast[kb + 1][0] - cast[kb][0] < 0.3:
                    kb += 1
                seg["i0"] = kb + 1
            if not any(len(squash(plain(cast[k][2]))) > 3 for k in range(seg["i0"], seg["i1"])):
                cut = True
            pending_prompt = None
        elif pending_prompt:
            seg["prompt"], pending_prompt = pending_prompt, None
    order.append({**seg, "skip": bool(cut)})

# cuts: end a terminal shot just before the given text appears (what follows is replayed off screen)
for rule in EDIT.get("cut", []):
    for seg in order:
        if seg["type"] == "claude" and not seg["skip"] and seg.get("beat") == rule["beat"]:
            clocks, _, _ = pace(seg["i0"], seg["i1"], seg["t0"], cap_for(seg))
            _, k = match_time(seg["i0"], seg["i1"], clocks, rule["on"])
            if k is not None:
                seg["i1"] = seg["i0"] + k
                break

shown = [s for s in order if not s["skip"]]
first_signin = next((s for s in shown if s.get("kind") == "signin"), None)
first_approval = next((s for s in shown if s.get("kind") == "approval"), None)

# captions: each beat's script is consumed in order, each line when its moment comes
SCRIPT = {b: list(v) for b, v in EDIT.get("captions", {}).items()}


def plan(seg):
    """Duration, caption timeline (seconds within the segment), location timeline and drawing data."""
    beat, script = seg.get("beat"), SCRIPT.get(seg.get("beat"), [])
    caps, draw = [], {}
    if seg["type"] == "shell":
        t_type = 0.05   # the command appears at once: no typing is faked
        hl = seg.get("highlight", DEFAULT_HL.get((rung(beat), "shell")))
        out_at = 0.25 + t_type + 0.25
        out_lines = seg.get("out", "").split("\n") if seg.get("out") else []
        line_step = min(0.14, 2.8 / len(out_lines)) if len(out_lines) > 14 else 0
        shown_at = out_at + line_step * len(out_lines)
        hl_line = next((k for k, l in enumerate(out_lines) if hl and re.search(hl, l, re.I)), None)
        hl_at = out_at + 0.2 + (line_step * hl_line if hl_line is not None else 0)
        hold = 2.6 if hl_line is not None else 1.6
        if len(out_lines) > 14:
            hold = max(hold, min(6.0, 2.0 + 0.2 * len(out_lines)))   # a long printout needs time to read
        dur = shown_at + hold
        draw = {"cmd": seg["cmd"], "out": seg.get("out", ""), "typeDur": t_type, "outAt": out_at, "lineStep": line_step,
                "hl": hl, "hlAt": hl_at}
        while script and "shell" in script[0] and re.search(script[0]["shell"], seg["cmd"]):
            line = script.pop(0)
            k = next((n for n, l in enumerate(out_lines) if line.get("line") and re.search(line["line"], l)), None)
            t = out_at + (line_step * k + 0.3 if k is not None else 0) if line.get("line") else 0.0
            caps.append([t, line["text"]])
            dur = max(dur, t + 2.8)
        locs = [[0, LOC.get(seg.get("window"), seg.get("window") or "Terminal")]]
    elif seg["type"] == "claude":
        clocks, last, jumps = pace(seg["i0"], seg["i1"], seg["t0"], cap_for(seg))
        hl = seg.get("highlight", DEFAULT_HL.get((rung(beat), "claude")))
        hl_at, _ = match_time(seg["i0"], seg["i1"], clocks, hl) if hl else (None, None)
        k0, ends = 0, [last + 1.0]
        while script and "claude" in script[0]:
            t, k = match_time(seg["i0"], seg["i1"], clocks, script[0]["claude"], k0)
            if t is None:
                break
            t = 0.0 if t < 0.8 else t - 0.1   # right at the cut: change with the shot, not a moment after it
            caps.append([t, script.pop(0)["text"]]); k0 = k + 1
            ends.append(caps[-1][0] + 2.6)
        if hl_at is not None:
            ends.append(hl_at + 2.2)
        dur = max(ends)
        draw = {"i0": seg["i0"], "i1": seg["i1"], "clock": clocks, "fresh": bool(seg.get("fresh")),
                "freshAt": seg.get("fresh_at", seg["i0"]), "prompt": seg.get("prompt"),
                "cols": COLS, "rows": ROWS, "hl": hl, "hlAt": hl_at, "jumps": jumps}
        locs = [[0, LOC["Claude terminal"] if seg.get("prompt") else LOC["claude"]]]
    elif seg["type"] in ("editor", "file"):
        draw, dur = plan_editor(seg)
        if script and "editor" in script[0]:
            caps.append([0.0, script.pop(0)["text"]])
        locs = [[0, f"Editor · {draw['name']}"]]
    else:
        idx = seg["_i"]
        if seg.get("still"):
            out = WORK / f"m{idx:03d}"; out.mkdir()
            ffmpeg("-i", str(seg["image"]), "-q:v", "2", str(out / "00001.jpg"))
            n = int(round(seg.get("dur", 4.0) * FPS))
            w, h = map(int, subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                            "stream=width,height", "-of", "csv=p=0", str(out / "00001.jpg")],
                                           capture_output=True, text=True).stdout.strip().split(","))
            keys = [{"t": k.get("t", 0), "region": k["region"], **({"ease": k["ease"]} if k.get("ease") else {})} for k in seg["keys"]]
            boxes = [{"t0": x["from"], "t1": x.get("to", 1e9), "rect": x["rect"]} for x in seg.get("boxes", [])]
            draw = {"type": "media", "keys": keys, "boxes": boxes, "dir": out.as_uri(), "frames": [1] * n, "w": w, "h": h}
            return n / FPS, [[0.0, seg["caption"]]], [[0, seg.get("loc", "Harbor Bank")]], draw
        if seg.get("peek"):
            pieces, keys, boxes, locs, info = plan_peek(seg)
        elif seg["type"] == "console":
            pieces, keys, boxes, locs, info = plan_console(seg)
        else:
            pieces, keys, boxes, locs, info = plan_browser(seg, seg is first_signin or seg is first_approval)
        src = info["src"] if "src" in info else build_frames(pieces)[0]
        draw = {"keys": keys, "boxes": boxes, "overlay": info.get("overlay"), "jumps": info.get("jumps", []),
                **extract(seg["video"], src, idx)}
        dur = len(src) / FPS
        print(f"     media {Path(seg['video']).parent.name}/{Path(seg['video']).name}: card {info.get('card')} result {info.get('result')}", flush=True)
        if seg.get("caption") and seg.get("peek"):
            caps.append([0.0, seg["caption"]])
        while not seg.get("peek") and script and "clip" in script[0] and script[0]["clip"] == (seg.get("kind") or seg["type"]):
            line = script.pop(0)
            phase = line.get("phase")
            caps.append([info.get(phase, dur) if phase in ("result", "card") else 0.0, line["text"]])
        draw["type"] = "media"
    return dur, caps, locs, draw


def source_text(v):
    """Editor before/after: the text itself, or a path to it (absolute, or under the run or the repository)."""
    if v and "\n" not in v:
        for base in (Path("/"), RUN, TOOLS.parent.parent, TOOLS.parent):
            f = base / v
            if f.is_file():
                return f.read_text()
    return v or ""


def plan_editor(seg):
    """Marker line first (~1.8 s), the added block line by line, a save toast, a hold: 8-10 s in all."""
    src = EDIT.get("editor_sources", {}).get(seg.get("beat"), {})   # current files instead of the captured text
    before = source_text(src.get("before") or seg.get("before")).rstrip("\n").split("\n")
    after = source_text(src.get("after") or seg.get("after", seg.get("text"))).rstrip("\n").split("\n")
    p = 0
    while p < min(len(before), len(after)) and before[p] == after[p]:
        p += 1
    s = 0
    while s < min(len(before), len(after)) - p and before[-1 - s] == after[-1 - s]:
        s += 1
    added = after[p:len(after) - s]
    marker = next((i for i, l in enumerate(before) if "step 3 goes here" in l or "⬇" in l), max(0, p - 1))
    step = max(0.06, min(0.16, 2.6 / max(1, len(added))))
    t_add = 1.9
    t_toast = t_add + len(added) * step + 0.7
    dur = max(8.0, min(10.0, t_toast + 2.8))
    after_ref = str(seg.get("after") or "")
    name = seg.get("path") or (Path(after_ref).name if after_ref and "\n" not in after_ref else "server.py")
    if re.fullmatch(r"step\d+\.py", name):
        name = "server.py"      # the demo's staged copies are one file to the viewer
    return {"before": before, "after": after, "p": p, "s": s, "added": added, "marker": marker, "step": step,
            "tHint": 1.0, "tAdd": t_add, "tToast": t_toast, "name": name, "type": "editor"}, dur


PEEK_DEFAULT = {"from": "c-1-1.0", "to": "c-1+4.0", "keys": [{"at": "c-1-1.0", "region": AGENT}]}


def peeks_after(ch):
    out = []
    for p in (p for p in EDIT.get("peeks", []) if p["after"] == ch["id"]):
        f = RUN / "peeks" / f"{p['file']}.json"
        if not f.exists():
            continue
        meta = json.loads(f.read_text())
        if Path(meta["video"]).exists():
            meta["video"] = normalize(meta["video"])
            out.append({**PEEK_DEFAULT, **meta, **p, "type": "console", "peek": True, "beat": ch["beats"][0]})
    return out


def stills_after(beat):
    return [{**st, "type": "console", "still": True, "beat": beat, "image": str(RUN / st["image"])}
            for st in EDIT.get("stills", []) if st["after"] == beat and (RUN / st["image"]).exists()]


# final running order: intro, per step a title card, its segments, its peeks; an end card
timeline = []
if EDIT.get("intro"):
    timeline.append({"type": "card", "dur": 3.5, "label": "", **EDIT["intro"]})
current = None
for seg in order:
    ch = CHAPTER_OF.get(seg.get("beat"))
    if not seg["skip"] and ch and ch is not current:
        if current:
            timeline += peeks_after(current)
        timeline.append({"type": "card", "dur": 3.0, **ch["card"]})
        current = ch
    timeline.append(seg)
if current:
    timeline += peeks_after(current)
if EDIT.get("outro"):
    timeline.append({"type": "card", "dur": 3.0, "label": "", **EDIT["outro"]})
for beat in {st["after"] for st in EDIT.get("stills", [])}:   # stills go right after the beat's last shown segment
    last = max((k for k, sg in enumerate(timeline) if sg.get("beat") == beat and not sg.get("skip") and not sg.get("peek")), default=None)
    if last is not None:
        timeline[last + 1:last + 1] = stills_after(beat)
for i, seg in enumerate(timeline):
    seg["_i"] = i

# ---------- plan every shown segment, then the captions' continuity and the fades ----------
plans = {}
for i, seg in enumerate(timeline):
    if seg.get("skip"):
        continue
    if seg["type"] == "card":
        plans[i] = {"type": "card", "dur": seg["dur"], "label": seg.get("label", ""), "title": seg.get("title", ""),
                    "sub": seg.get("sub", ""), "caps": [], "locs": [], "chip": None}
        continue
    dur, caps, locs, draw = plan(seg)
    ch = CHAPTER_OF.get(seg.get("beat"))
    plans[i] = {"type": seg["type"], **draw, "dur": dur, "caps": caps, "locs": locs, "chip": ch["chip"] if ch else None}
# the terminal shot right after a browser clip shows the outcome: long enough to read, its line boxed
order_idx = sorted(plans)
for a, b2 in zip(order_idx, order_idx[1:]):
    pa, pb = plans[a], plans[b2]
    if pa["type"] == "media" and pb["type"] == "claude" and timeline[a].get("beat") == timeline[b2].get("beat"):
        pb["dur"] = max(pb["dur"], 2.4)
        if pb.get("hlAt") is None and pb.get("hl"):
            pb["hlAt"] = 0.3
for beat, rest in SCRIPT.items():
    if rest:
        print(f"warning: captions never shown for {beat}: {[r['text'] for r in rest]}", flush=True)

# a bridge line at the end of a beat (held over its last frame)
for beat, br in EDIT.get("bridge", {}).items():
    last = max((i for i, s in enumerate(timeline) if i in plans and s.get("beat") == beat and not s.get("peek")), default=None)
    if last is not None:
        p = plans[last]
        p["caps"].append([p["dur"], br["text"]]); p["dur"] += br.get("hold", 3.0)

shown_idx = [i for i in sorted(plans)]
seen_beats = set()
for i in shown_idx:
    if plans[i]["type"] == "claude" and timeline[i].get("beat") not in seen_beats:
        plans[i]["beatStart"] = True
    if plans[i]["type"] != "card":
        seen_beats.add(timeline[i].get("beat"))
running, prev_beat = "", None
for n, i in enumerate(shown_idx):
    p, seg = plans[i], timeline[i]
    if p["type"] == "card":
        running, prev_beat = "", None
        continue
    if seg.get("beat") != prev_beat and not seg.get("peek"):
        running = ""
    prev_beat = seg.get("beat")
    if not p["caps"] or p["caps"][0][0] > 0:
        p["caps"].insert(0, [0.0, running])
    p["capIn"] = p["caps"][0][1] != running
    running = p["caps"][-1][1]
for n, i in enumerate(shown_idx):
    p = plans[i]
    prev_p = plans[shown_idx[n - 1]] if n else None
    next_p = plans[shown_idx[n + 1]] if n + 1 < len(shown_idx) else None
    p["fadeIn"] = 0.2 if p["type"] != "card" and (prev_p is None or prev_p["type"] == "card") else 0
    p["fadeOut"] = 0.15 if p["type"] != "card" and (next_p is None or next_p["type"] == "card") else 0
    if p["type"] != "card":
        nxt_first = next_p["caps"][0][1] if next_p and next_p["type"] != "card" else ""
        p["capOut"] = bool(p["caps"]) and p["caps"][-1][1] != nxt_first

CALLOUTS = EDIT.get("callouts", {})
beat_clock = {}


def pause_schedule(seg, d_out):
    """Output frames for one segment as (time, note): the plain timeline, held still for each callout that falls in it.
    A callout's "at" is seconds into its beat's clip without pauses, so it stays put when earlier callouts change."""
    beat = seg.get("beat")
    counted = beat and seg["type"] != "card" and not seg.get("peek")
    start = beat_clock.get(beat, 0.0)
    notes = sorted((c["at"] - start, c) for c in CALLOUTS.get(beat, []) if counted and start <= c["at"] < start + d_out) \
        if counted else []
    sched = []
    for f in range(max(1, math.ceil(d_out * FPS))):
        t = f / FPS
        while notes and notes[0][0] <= t:
            tn, c = notes.pop(0)
            sched += [(tn, {"rect": c["rect"], "text": c["text"]})] * int(round(c.get("hold", 3.5) * FPS))
        sched.append((t, None))
    if counted:
        beat_clock[beat] = start + d_out
    return sched


# ---------- draw ----------
parts = {}
with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--allow-file-access-from-files"])
    page = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=A.dpr)
    page.goto((TOOLS / "stage.html").as_uri())
    page.wait_for_function("() => window.Terminal && document.fonts.status === 'loaded'", timeout=30000)
    page.evaluate("""() => Promise.all(['600 40px Sora', '28px "JetBrains Mono"', '28px "Noto Sans Symbols 2"',
                                         '28px "Noto Sans Symbols"', '28px "Noto Sans Math"'].map(f => document.fonts.load(f, '⏺✻❯⎿◉')))""")
    page.wait_for_timeout(500)
    page.evaluate("c => loadCast(c)", cast)
    for i, seg in enumerate(timeline):
        if seg.get("skip"):
            if seg["type"] == "claude":
                page.evaluate("s => skip(s)", {"type": "claude", "i0": seg["i0"], "i1": seg["i1"], "fresh": bool(seg.get("fresh")),
                                               "freshAt": seg.get("fresh_at", seg["i0"]), "cols": COLS, "rows": ROWS})
            print(f"{i:03d} cut     {seg.get('beat') or '':22s} {seg['type']}", flush=True)
            continue
        p = plans[i]
        page.evaluate("s => setup(s)", p)
        frames = WORK / f"{i:03d}"; frames.mkdir()
        sched, last = pause_schedule(seg, p["dur"] / PLAYBACK), None
        for f, (t, note) in enumerate(sched):
            page.evaluate("c => note(c)", note)
            changed = page.evaluate("t => frame(t)", t * PLAYBACK)
            target = frames / f"{f:05d}.jpg"
            if changed or last is None:
                page.screenshot(path=str(target), type="jpeg", quality=92); last = target
            else:
                target.hardlink_to(last)
        out = WORK / f"{i:03d}.mp4"
        ffmpeg("-framerate", str(FPS), "-i", str(frames / "%05d.jpg"), *X264, str(out))
        shutil.rmtree(frames)
        parts[i] = out
        caps = " | ".join(c for _, c in p["caps"] if c)
        print(f"{i:03d} {p['type']:7s} {seg.get('beat') or '':22s} {p['dur']:5.1f}s  {caps[:110]}", flush=True)
    b.close()


def join(files, out, edge_fades=False):
    """Hard cuts; optionally fade in from / out to the navy background at the ends."""
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{f}'\n" for f in files))
    length = sum(duration(f) for f in files)
    vf = ["fps=30", "format=yuv420p"]
    if edge_fades:
        vf += [f"fade=t=in:st=0:d=0.2:color={NAVY}", f"fade=t=out:st={max(0, length - 0.15):.3f}:d=0.15:color={NAVY}"]
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(lst), "-vf", ",".join(vf), *X264, "-movflags", "+faststart", str(out))
    lst.unlink()
    return length


# ---------- outputs: per-beat clips for the slides (no cards, no peeks) and the full video ----------
if not A.no_clips:
    CLIPS.mkdir(parents=True, exist_ok=True)
    beats = []
    for i in parts:
        s = timeline[i]
        if s["type"] != "card" and not s.get("peek") and s.get("beat") and s["beat"] not in beats:
            beats.append(s["beat"])
    for beat in beats:
        name = CHAPTER_OF[beat].get("clips", {}).get(beat, beat)
        files = [parts[i] for i in sorted(parts) if timeline[i].get("beat") == beat and timeline[i]["type"] != "card"
                 and not timeline[i].get("peek")]
        print(f"clip {name}: {join(files, CLIPS / f'{name}.mp4', edge_fades=True):.1f}s", flush=True)
if not A.no_video:
    print(f"wrote {OUT} ({join([parts[i] for i in sorted(parts)], OUT):.1f}s)")
