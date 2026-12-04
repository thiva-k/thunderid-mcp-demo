"""Check that browser videos are true full-frame 2x: every frame's content reaches the frame's right and bottom edges
(no grey padding quadrant, the sign of 1x frames placed in a 2x video). Checks every frame, and extracts N evenly spaced
frames per video (default 12) as PNGs plus a contact sheet for a visual check.
  check_videos.py VIDEO... [--samples N] [--out DIR]"""
import argparse
import json
import re
import subprocess
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("videos", nargs="+")
ap.add_argument("--samples", type=int, default=12)
ap.add_argument("--out", default=None)
A = ap.parse_args()

REGIONS = {"quadrant": "crop=iw/2:ih/2:iw/2:ih/2", "right": "crop=iw/50:ih:iw-iw/50:0", "bottom": "crop=iw:ih/50:0:ih-ih/50"}


def probe(v):
    s = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                        "stream=width,height,nb_read_frames,r_frame_rate:format=duration", "-of", "json", v],
                       capture_output=True, text=True).stdout
    j = json.loads(s)
    st = j["streams"][0]
    return int(st["width"]), int(st["height"]), int(st["nb_read_frames"]), float(j["format"]["duration"]), st["r_frame_rate"]


def grey(v, crop, extra=()):
    err = subprocess.run(["ffmpeg", "-hide_banner", *extra, "-i", v, "-fps_mode", "passthrough", "-vf",
                          f"{crop},signalstats,metadata=print", "-f", "null", "-"], capture_output=True, text=True).stderr
    lo = [int(x) for x in re.findall(r"YMIN=(\d+)", err)]
    hi = [int(x) for x in re.findall(r"YMAX=(\d+)", err)]
    return [a >= 110 and b <= 140 for a, b in zip(lo, hi)]   # flat mid-grey: padding


report = []
for v in A.videos:
    w, h, n, dur, rate = probe(v)
    padded = [any(x) for x in zip(*(grey(v, c) for c in REGIONS.values()))]
    out = (Path(A.out) / f"{Path(v).parent.name}-{Path(v).stem}") if A.out else Path(v).with_suffix(".check")
    out.mkdir(parents=True, exist_ok=True)
    samples = []
    for k in range(A.samples):
        t = (k + 0.5) * dur / A.samples
        png = out / f"frame{k:02d}.png"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", v, "-frames:v", "1", str(png)], check=True)
        sw, sh = (int(x) for x in subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of",
                                                  "csv=p=0", str(png)], capture_output=True, text=True).stdout.strip().split(","))
        sp = any(any(grey(str(png), c)) for c in REGIONS.values())
        samples.append({"t": round(t, 2), "size": f"{sw}x{sh}", "fills": (sw, sh) == (w, h) and not sp})
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(out / "frame%02d.png"), "-vf",
                    f"scale=480:-1,tile=4x{(A.samples + 3) // 4}", "-frames:v", "1", str(out / "sheet.png")])
    r = {"video": v, "size": f"{w}x{h}", "fps": rate, "duration": round(dur, 2), "frames": n,
         "frames_filling": f"{len(padded) - sum(padded)}/{len(padded)}",
         "samples_filling": f"{sum(s['fills'] for s in samples)}/{len(samples)}", "samples": samples, "dir": str(out)}
    report.append(r)
    print(json.dumps({k: r[k] for k in ("video", "size", "fps", "duration", "frames", "frames_filling", "samples_filling")}),
          flush=True)
(Path(A.out or ".") / "check_videos.json").write_text(json.dumps(report, indent=1)) if A.out else None
