"""Build recording/page/: the recording page (index.html), a web-sized copy of the video and a poster frame."""
import json, subprocess
from pathlib import Path

REC = Path(__file__).resolve().parent.parent
RUN, PAGE = REC / "run", REC / "page"
PAGE.mkdir(exist_ok=True)
segments = json.loads((RUN / "storyboard.json").read_text())["segments"]
parts = sorted((RUN / "render").glob("[0-9][0-9][0-9].mp4"))
starts, t = [], 0.0
for p in parts:
    starts.append(t)
    t += float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)]))

WHAT = {0: ("Intro", "What we build and secure"),
        1: ("Act 1 · An open server", "Two tools, no security; a stranger moves $3,000 with curl"),
        2: ("Act 2 · Sign-in", "MCP resource server, user and MCP client in the console; 401, metadata, sign-in"),
        3: ("Act 3 · Scopes and consent", "Tool permissions, role and consent flow; 403 and step-up consent"),
        4: ("Act 4 · Approve each transfer", "The transfer intent and the CIBA app; Maya's phone approves, lowers, denies"),
        5: ("Summary", "What ThunderID added")}
chapters = [(starts[i], *WHAT[s["act"]]) for i, s in enumerate(segments) if s["type"] == "card"]
items = "\n".join(
    f'    <li><button type="button" data-t="{round(s, 1)}"><span class="time">{int(s // 60)}:{int(s % 60):02d}</span>'
    f'<span class="name">{n}</span><span class="what">{w}</span></button></li>' for s, n, w in chapters)

subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(REC / "harbor-bank-demo.mp4"), "-c:v", "libx264",
                "-crf", "27", "-preset", "slow", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                str(PAGE / "harbor-bank-demo.mp4")], check=True)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(chapters[2][0] + 20), "-i",
                str(REC / "harbor-bank-demo.mp4"), "-frames:v", "1", "-q:v", "3", str(PAGE / "poster.jpg")], check=True)

html = (Path(__file__).parent / "page.template.html").read_text().replace("{{CHAPTERS}}", items)
(PAGE / "index.html").write_text(html)
print("\n".join(f"{int(s // 60)}:{int(s % 60):02d} {n}" for s, n, _ in chapters))
