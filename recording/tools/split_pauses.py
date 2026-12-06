"""Split each annotated clip at its callouts, for slides that wait for the presenter at every pause.

  python3 recording/tools/split_pauses.py [--edit EDIT.json]

For every beat with callouts in the edit, clips_dir/<beat>.mp4 (rendered with its pauses) becomes
clips_dir/<beat>-1.mp4 ... <beat>-N.mp4: part k runs from the end of pause k-1 to just after pause k appears, so
it stops on that pause's highlight; the last part runs to the end. Each part gets a cover still (its first frame)
at clips_dir/<beat>-k.jpg. The slides play one part per slide and the presenter's next press starts the next part.
"""
import argparse, json, subprocess
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ap = argparse.ArgumentParser()
ap.add_argument("--edit", default=str(TOOLS / "edit-rungs.json"))
A = ap.parse_args()
EDIT = json.loads(Path(A.edit).read_text())
CLIPS = TOOLS.parent / EDIT.get("clips_dir", "clips")
SHOW = 0.5   # seconds of each pause kept at the end of its part, so the highlight is up when the part stops
EDGE = 0.25  # the rendered clip fades in from and out to navy; the parts skip that, so each opens and stops on the picture


def duration(f):
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
                                capture_output=True, text=True, check=True).stdout)


def cut(src, a, b, out):
    args = ["ffmpeg", "-v", "error", "-y", "-ss", f"{a:.3f}", "-i", str(src)] + (["-t", f"{b - a:.3f}"] if b else []) + \
        ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-r", "30", "-an", "-movflags", "+faststart", str(out)]
    subprocess.run(args, check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(out), "-frames:v", "1", "-q:v", "2", str(out.with_suffix(".jpg"))], check=True)


for beat, callouts in EDIT.get("callouts", {}).items():
    src = CLIPS / f"{beat}.mp4"
    starts, held = [], 0.0
    for c in sorted(callouts, key=lambda c: c["at"]):   # where each pause begins in the rendered clip
        starts.append((c["at"] + held, c.get("hold", 3.5)))
        held += c.get("hold", 3.5)
    a = EDGE
    for k, (p, hold) in enumerate(starts, 1):
        cut(src, a, p + SHOW, CLIPS / f"{beat}-{k}.mp4")
        a = p + hold
    cut(src, a, duration(src) - EDGE, CLIPS / f"{beat}-{len(starts) + 1}.mp4")
    parts = [CLIPS / f"{beat}-{k}.mp4" for k in range(1, len(starts) + 2)]
    print(beat, " ".join(f"{p.stem}:{duration(p):.1f}s" for p in parts))
