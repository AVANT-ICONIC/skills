#!/usr/bin/env python3
"""Adaptive motion-aware video review prep.

Analyzes *every* sampled frame of a video, measures motion per frame, groups
frames into holds/moves/cuts, keeps an adaptive, motion-proportional set of
frames, records near-duplicates with their covered time ranges, flags small
regional changes inside near-static scenes, draws a motion timeline and motion
paths, and can align a reference video against a candidate.

It deliberately does not call an LLM. The caller inspects the resulting
sheets, timeline, paths and crops with its image tool.

Dependencies: Python 3, ffmpeg/ffprobe, Pillow. No other packages.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# --- tunables (all CLI-overridable) ---------------------------------------
METRIC_W = 192                 # analysis frame width (gray)
GRID_COLS, GRID_ROWS = 32, 18  # motion localization grid
THRESH_CUT = 38.0              # mean luma diff that counts as a hard cut
                               # NOTE: gradual seek/fade transitions below this
                               # merge into one segment; aHash-jump detection
                               # was tried and rejected (noise-dominated on
                               # low-contrast frames). Spike force-keep and
                               # per-second quotas still cover such videos.
THRESH_STILL = 1.5             # below this mean diff: no visible motion
THRESH_LOW = 4.0               # below this: minimal motion
THRESH_MED = 10.0              # below this: moderate motion; else heavy
DUP_HAMMING = 6                # aHash (256-bit) distance counted as duplicate
ALERT_CELL = 24                # grid cell diff counted as a hot region
ALERT_MAX_SCORE = 4.0          # ...while the whole frame stays near-static
ALERT_GAP = 0.6                # seconds; grouping gap for alert events
MAX_ALERTS = 8
DEFAULT_MAX_KEPT = 120
DEFAULT_MAX_ANALYZED = 6000    # frames; beyond this the sample fps is reduced
VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv", ".wmv"}

CLASS_QUOTA = {                # frames per second of segment, (min, max)
    "still": (0.0, (1, 1)),
    "low": (0.5, (1, 4)),
    "medium": (1.0, (2, 12)),
    "high": (2.0, (3, 30)),
}


def run(cmd, check=True):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if check and p.returncode != 0:
        msg = p.stderr.strip() or p.stdout.strip() or f"exit {p.returncode}"
        raise RuntimeError(f"command failed: {' '.join(cmd[:4])}...\n{msg}")
    return p


def fmt_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    total_ms = int(round(seconds * 1000))
    total_s, ms = divmod(total_ms, 1000)
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}.{ms:03d}"
    return f"{m:02d}:{s:02d}.{ms:03d}"


def parse_time(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    parts = text.split(":")
    try:
        if len(parts) == 1:
            return float(parts[0])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        pass
    raise ValueError(f"invalid time {value!r}; use SS, MM:SS, or HH:MM:SS")


def probe(video: Path) -> dict:
    if not shutil.which("ffprobe"):
        raise RuntimeError("ffprobe is required")
    p = run([
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", str(video),
    ])
    data = json.loads(p.stdout or "{}")
    streams = data.get("streams", [])
    vs = next((s for s in streams if s.get("codec_type") == "video"), {})
    fmt = data.get("format", {})
    duration = float(fmt.get("duration") or vs.get("duration") or 0.0)
    rate = vs.get("avg_frame_rate") or vs.get("r_frame_rate") or "0/1"
    try:
        num, den = rate.split("/")
        fps = float(num) / float(den) if float(den) else 0.0
    except Exception:
        fps = 0.0
    return {
        "duration_seconds": duration,
        "width": vs.get("width"),
        "height": vs.get("height"),
        "codec": vs.get("codec_name"),
        "fps": fps,
    }


# --- per-frame analysis ----------------------------------------------------

def ahash(img, size: int = 16) -> int:
    """Average hash of a PIL L image as a Python int (size*size bits)."""
    small = img.resize((size, size))
    px = list(small.getdata())
    mean = sum(px) / len(px)
    bits = 0
    for v in px:
        bits = (bits << 1) | (1 if v >= mean else 0)
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def analyze_frames(video: Path, work: Path, sample_fps: float, max_analyzed: int,
                   duration: float, native_fps: float) -> tuple[list[dict], float, str | None]:
    """Decode frames at sample_fps (0 = native), return per-frame metrics.

    Each frame record: n, t, score (mean abs luma diff vs previous frame,
    0-255), cells (GRID_COLS*GRID_ROWS localized diffs), hash, cx, cy
    (motion centroid in grid units). Returns (frames, fps_used, note).
    """
    note = None
    fps = sample_fps
    if fps <= 0:
        fps = native_fps if native_fps > 0 else 30.0
    if max_analyzed > 0 and duration > 0 and fps * duration > max_analyzed:
        fps = max_analyzed / duration
        note = (f"native sampling would exceed --max-analyzed ({max_analyzed}); "
                f"analysis throttled to {fps:.2f} fps")
    vf_fps = f"fps={fps:.6f}," if sample_fps > 0 or note else ""

    from PIL import Image, ImageChops  # deferred: hard requirement here

    probe_meta = probe(video)
    w, h = probe_meta.get("width") or 0, probe_meta.get("height") or 0
    if not w or not h:
        raise RuntimeError("could not probe video dimensions")
    mh = max(2, int(round(METRIC_W * h / w / 2)) * 2)
    frame_bytes = METRIC_W * mh

    err_path = work / "analyze_showinfo.log"
    frames: list[dict] = []
    with open(err_path, "w") as errf:
        proc = subprocess.Popen([
            "ffmpeg", "-hide_banner", "-i", str(video),
            "-vf", f"{vf_fps}showinfo,scale={METRIC_W}:{mh},format=gray",
            "-f", "rawvideo", "-pix_fmt", "gray", "-",
        ], stdout=subprocess.PIPE, stderr=errf)
        assert proc.stdout is not None

        def read_exact(n: int) -> bytes:
            buf = b""
            while len(buf) < n:
                chunk = proc.stdout.read(n - len(buf))
                if not chunk:
                    break
                buf += chunk
            return buf

        # stream frame by frame: memory stays flat even for exhaustive
        # analysis of long videos (--max-analyzed 0)
        prev = None
        anchor = None  # first frame after the last hard cut: catches slow drift
        i = 0
        while True:
            buf = read_exact(frame_bytes)
            if len(buf) < frame_bytes:
                break
            img = Image.frombytes("L", (METRIC_W, mh), buf)
            if prev is None:
                score = 0.0
                cells = bytes(GRID_COLS * GRID_ROWS)
                cx = cy = -1.0
            else:
                diff = ImageChops.difference(img, prev)
                hist = diff.histogram()
                total = sum(hist)
                mean_abs = sum(v * c for v, c in enumerate(hist)) / total if total else 0.0
                hot = sum(hist[25:])  # pixels that clearly changed
                frac_hot = hot / total if total else 0.0
                # combined score: mean diff + changed-area term, so a small but
                # real moving object does not read as a static frame
                score = mean_abs + 25.0 * frac_hot
                grid = diff.resize((GRID_COLS, GRID_ROWS))
                cells = bytes(grid.getdata())
                wsum = sum(cells)
                if wsum > 0:
                    cx = sum((idx % GRID_COLS) * v for idx, v in enumerate(cells)) / wsum
                    cy = sum((idx // GRID_COLS) * v for idx, v in enumerate(cells)) / wsum
                else:
                    cx = cy = -1.0
            if score >= THRESH_CUT or anchor is None:
                anchor = img
            if anchor is not None and anchor is not img:
                ddiff = ImageChops.difference(img, anchor)
                cells_a = bytes(ddiff.resize((GRID_COLS, GRID_ROWS)).getdata())
            else:
                cells_a = bytes(GRID_COLS * GRID_ROWS)
            frames.append({
                "n": i,
                "t": 0.0,  # fixed up from showinfo after the pass
                "score": round(score, 3),
                "cells": cells,
                "cells_a": cells_a,
                "hash": ahash(img),
                "cx": round(cx, 2),
                "cy": round(cy, 2),
            })
            prev = img
            i += 1
        proc.wait()
    if proc.returncode != 0:
        tail = err_path.read_text(errors="ignore")[-800:]
        raise RuntimeError(f"ffmpeg analysis pass failed\n{tail}")

    pts: list[float] = []
    rx = re.compile(r"\bpts_time:([0-9.+-]+)")
    for line in err_path.read_text(errors="ignore").splitlines():
        m = rx.search(line)
        if m:
            try:
                pts.append(float(m.group(1)))
            except ValueError:
                pass
    n_frames = len(frames)
    if n_frames == 0:
        raise RuntimeError("analysis pass decoded zero frames")
    if len(pts) < n_frames:  # fallback: uniform timing
        pts.extend([(j + 0.5) / fps for j in range(len(pts), n_frames)])
    for j, f in enumerate(frames):
        f["t"] = round(pts[j], 3)
    return frames, fps, note


# --- segmentation -----------------------------------------------------------

def classify(mean_score: float) -> str:
    if mean_score < THRESH_STILL:
        return "still"
    if mean_score < THRESH_LOW:
        return "low"
    if mean_score < THRESH_MED:
        return "medium"
    return "high"


def segment_frames(frames: list[dict]) -> tuple[list[dict], list[dict]]:
    """Split into segments at hard cuts; classify by mean motion.

    Returns (segments, cuts). A cut record holds the frame index after the
    cut and its timestamp.
    """
    segments: list[dict] = []
    cuts: list[dict] = []
    start = 0
    for i in range(1, len(frames)):
        if frames[i]["score"] >= THRESH_CUT:
            cuts.append({"n": frames[i]["n"], "t": frames[i]["t"]})
            segments.append({"i0": start, "i1": i - 1})
            start = i
    segments.append({"i0": start, "i1": len(frames) - 1})

    out = []
    for idx, seg in enumerate(segments):
        i0, i1 = seg["i0"], seg["i1"]
        if i1 <= i0:
            # lone frame between two cuts: recorded via the cut list already
            continue
        members = frames[i0:i1 + 1]
        scores = [f["score"] for f in members[1:]] or [0.0]
        mean = sum(scores) / len(scores)
        # localized-motion activity: frames with at least one hot grid cell,
        # against the previous frame or the segment anchor (slow drift)
        active = sum(1 for f in members[1:]
                     if max(f["cells"]) >= ALERT_CELL
                     or max(f["cells_a"]) >= ALERT_CELL)
        active_frac = active / max(1, len(members) - 1)
        cls = classify(mean)
        if cls == "still" and active_frac >= 0.4:
            # a small object moving across a static scene reads near-zero on a
            # global mean; persistent hot regions mean it is not a hold
            cls = "low"
        t0, t1 = members[0]["t"], members[-1]["t"]
        out.append({
            "id": idx + 1,
            "i0": i0,
            "i1": i1,
            "t0": round(t0, 3),
            "t1": round(t1, 3),
            "duration": round(max(0.0, t1 - t0), 3),
            "frames_analyzed": len(members),
            "mean_score": round(mean, 3),
            "peak_score": round(max(scores), 3),
            "active_frac": round(active_frac, 3),
            "class": cls,
        })
    for new_id, seg in enumerate(out, 1):
        seg["id"] = new_id
    return out, cuts


# --- adaptive selection -----------------------------------------------------

def segment_quota(seg: dict, scale: float = 1.0) -> int:
    per_sec, (lo, hi) = CLASS_QUOTA[seg["class"]]
    if per_sec == 0.0:
        return 1
    q = round(seg["duration"] * per_sec * scale)
    return max(lo, min(hi, q)) if scale >= 1.0 else max(1, min(hi, q))


def pick_in_segment(frames: list[dict], seg: dict, quota: int) -> list[int]:
    """Pick frame indexes (absolute n) spaced by equal cumulative motion."""
    members = frames[seg["i0"]:seg["i1"] + 1]
    if quota >= len(members):
        return [f["n"] for f in members]
    picked = [members[0]["n"]]
    if quota == 1:
        return [members[len(members) // 2]["n"]] if seg["class"] == "still" else picked
    total = sum(f["score"] for f in members[1:])
    if total <= 0:  # no measurable motion: space evenly in time
        step = len(members) / quota
        return sorted({members[min(len(members) - 1, round(k * step))]["n"]
                       for k in range(quota)})
    step = total / quota
    acc = 0.0
    for f in members[1:]:
        acc += f["score"]
        if acc >= step:
            picked.append(f["n"])
            acc = 0.0
        if len(picked) >= quota:
            break
    last = members[-1]["n"]
    if len(picked) < quota and picked[-1] != last:
        picked.append(last)
    return sorted(set(picked))


def select_frames(frames: list[dict], segments: list[dict], cuts: list[dict],
                  max_kept: int) -> list[dict]:
    """Adaptive selection; returns kept records sorted by time."""
    scale = 1.0
    kept: dict[int, dict] = {}
    while True:
        kept = {}
        for seg in segments:
            q = segment_quota(seg, scale)
            for n in pick_in_segment(frames, seg, q):
                kept[n] = {"n": n, "segment": seg["id"], "reason": seg["class"]}
        # cut boundary frames are always kept
        n_by = {f["n"]: idx for idx, f in enumerate(frames)}
        for cut in cuts:
            idx = n_by[cut["n"]]
            for j, reason in ((idx - 1, "cut-out"), (idx, "cut-in")):
                if 0 <= j < len(frames):
                    n = frames[j]["n"]
                    kept.setdefault(n, {"n": n, "segment": None, "reason": reason})
                    if kept[n]["reason"] not in ("cut-in", "cut-out"):
                        kept[n]["reason"] += "+" + reason
        if len(kept) <= max_kept or scale < 0.2:
            break
        scale *= 0.8
    # short anomalies: a frame whose motion is a strong local outlier is
    # always kept, even outside segment quotas (brief flashes, glitches)
    scores = [f["score"] for f in frames]
    half = 15
    for i, f in enumerate(frames):
        if f["score"] >= THRESH_CUT or f["score"] < THRESH_LOW:
            continue
        lo, hi = max(0, i - half), min(len(frames), i + half + 1)
        neighborhood = sorted(scores[lo:hi])
        med = neighborhood[len(neighborhood) // 2]
        if f["score"] > max(THRESH_LOW, 5.0 * med, med + 3.0):
            kept.setdefault(f["n"], {"n": f["n"], "segment": None,
                                     "reason": "spike"})

    out = []
    for n in sorted(kept):
        f = frames[n] if n < len(frames) else None
        if f is None:
            continue
        rec = dict(kept[n])
        rec["t"] = f["t"]
        rec["score"] = f["score"]
        out.append(rec)
    return out


def dedupe_kept(kept: list[dict], frames: list[dict]) -> tuple[list[dict], list[dict]]:
    """Drop near-identical consecutive frames inside one segment.

    Duplicates are not lost: each record names the covering frame and the
    time range it stood in for.
    """
    result: list[dict] = []
    dups: list[dict] = []
    for rec in kept:
        f = frames[rec["n"]]
        if (result and rec["reason"] not in ("cut-in", "cut-out")
                and "cut" not in rec["reason"]
                and result[-1]["segment"] == rec["segment"]):
            prev = result[-1]
            if hamming(frames[prev["n"]]["hash"], f["hash"]) <= DUP_HAMMING:
                dups.append({
                    "t": rec["t"],
                    "covered_by": prev["n"],
                    "covered_by_t": prev["t"],
                    "segment": rec["segment"],
                })
                prev["covers_until"] = rec["t"]
                continue
        result.append(rec)
    return result, dups


# --- region alerts (small changes inside near-static scenes) ---------------

ZONE_X = ("left", "center", "right")
ZONE_Y = ("top", "middle", "bottom")


def zone_label(col: int, row: int) -> str:
    x = ZONE_X[min(2, col * 3 // GRID_COLS)]
    y = ZONE_Y[min(2, row * 3 // GRID_ROWS)]
    return f"{y}-{x}"


def region_alerts(frames: list[dict], max_alerts: int = MAX_ALERTS) -> list[dict]:
    """Flag frames where one region changes sharply while the frame is static.

    Groups flagged frames into events (same hot area, small time gaps) and
    returns up to max_alerts events with time range, zone and crop box (in
    grid units, expanded).
    """
    flagged = []
    for f in frames:
        if f["score"] > ALERT_MAX_SCORE:
            continue
        cells = f["cells"]
        hot = [(i % GRID_COLS, i // GRID_COLS, v)
               for i, v in enumerate(cells) if v >= ALERT_CELL]
        if len(hot) > 12:
            continue  # broad change, not a localized region event
        if not hot and f["score"] <= THRESH_STILL:
            # slow drift vs the segment anchor (e.g. a creeping control)
            hot = [(i % GRID_COLS, i // GRID_COLS, v)
                   for i, v in enumerate(f["cells_a"]) if v >= ALERT_CELL]
        if hot and len(hot) <= 12:
            flagged.append((f, hot))

    events: list[dict] = []
    for f, hot in flagged:
        cols = [c for c, _, _ in hot]
        rows = [r for _, r, _ in hot]
        box = (min(cols), min(rows), max(cols), max(rows))
        if (events and f["t"] - events[-1]["t1"] <= ALERT_GAP
                and abs(box[0] - events[-1]["box"][0]) <= 4
                and abs(box[1] - events[-1]["box"][1]) <= 4):
            ev = events[-1]
            ev["t1"] = f["t"]
            ev["hits"] += 1
            b = ev["box"]
            ev["box"] = (min(b[0], box[0]), min(b[1], box[1]),
                         max(b[2], box[2]), max(b[3], box[3]))
            ev["peak"] = max(ev["peak"], max(v for _, _, v in hot))
        else:
            events.append({
                "t0": f["t"], "t1": f["t"], "hits": 1,
                "box": box, "peak": max(v for _, _, v in hot),
            })
    for ev in events:
        c0, r0, c1, r1 = ev["box"]
        ev["zone"] = zone_label((c0 + c1) // 2, (r0 + r1) // 2)
        ev["mid_t"] = round((ev["t0"] + ev["t1"]) / 2, 3)
        # expand crop box by ~60% in grid units, clamp to grid
        bw, bh = (c1 - c0 + 1), (r1 - r0 + 1)
        ex, ey = max(2, round(bw * 0.8)), max(2, round(bh * 0.8))
        cx, cy = (c0 + c1) // 2, (r0 + r1) // 2
        ev["crop_box"] = (
            max(0, cx - ex), max(0, cy - ey),
            min(GRID_COLS - 1, cx + ex), min(GRID_ROWS - 1, cy + ey),
        )
    events.sort(key=lambda e: (-e["hits"], -e["peak"]))
    return events[:max_alerts]


# --- extraction -------------------------------------------------------------

def extract_frame(video: Path, t: float, out_path: Path, width: int = 0,
                  crop: tuple | None = None, src_w: int = 0, src_h: int = 0) -> bool:
    """Extract one frame at time t. Optional crop box in GRID units."""
    vf = []
    if crop and src_w and src_h:
        c0, r0, c1, r1 = crop
        x = int(c0 / GRID_COLS * src_w)
        y = int(r0 / GRID_ROWS * src_h)
        w = max(2, int((c1 - c0 + 1) / GRID_COLS * src_w))
        h = max(2, int((r1 - r0 + 1) / GRID_ROWS * src_h))
        vf.append(f"crop={w}:{h}:{x}:{y}")
    if width:
        vf.append(f"scale={width}:-2")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1"]
    if vf:
        cmd += ["-vf", ",".join(vf)]
    cmd += ["-q:v", "3", str(out_path)]
    p = run(cmd, check=False)
    return p.returncode == 0 and out_path.exists()


def extract_kept(video: Path, kept: list[dict], out_dir: Path, width: int = 0) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("frame_*.jpg"):
        f.unlink()
    for idx, rec in enumerate(kept, 1):
        path = out_dir / f"frame_{idx:04d}_{rec['t']:.3f}s.jpg"
        if extract_frame(video, rec["t"], path, width=width):
            rec["index"] = idx
            rec["path"] = str(path.resolve())
    return [r for r in kept if r.get("path")]


def extract_alert_crops(video: Path, alerts: list[dict], out_dir: Path,
                        src_w: int, src_h: int) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("alert_*.jpg"):
        f.unlink()
    for idx, ev in enumerate(alerts, 1):
        path = out_dir / f"alert_{idx:02d}_{ev['mid_t']:.3f}s.jpg"
        if extract_frame(video, ev["mid_t"], path, crop=ev["crop_box"],
                         src_w=src_w, src_h=src_h):
            ev["crop_path"] = str(path.resolve())
    return alerts


# --- motion paths -----------------------------------------------------------

DIRECTIONS = ["E", "SE", "S", "SW", "W", "NW", "N", "NE"]


def direction_label(dx: float, dy: float) -> str:
    if abs(dx) < 0.2 and abs(dy) < 0.2:
        return "stationary"
    ang = math.atan2(dy, dx)  # grid y grows downward
    return DIRECTIONS[round(ang / (math.pi / 4)) % 8]


def segment_paths(frames: list[dict], segments: list[dict]) -> list[dict]:
    """Per moving segment: centroid polyline, length, displacement, direction."""
    paths = []
    for seg in segments:
        if seg["class"] == "still":
            continue
        pts = [(f["cx"], f["cy"], f["t"]) for f in frames[seg["i0"]:seg["i1"] + 1]
               if f["cx"] >= 0]
        if len(pts) < 2:
            continue
        length = sum(math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
                     for i in range(1, len(pts)))
        dx = pts[-1][0] - pts[0][0]
        dy = pts[-1][1] - pts[0][1]
        net = math.hypot(dx, dy)
        if length > GRID_COLS and net < 0.2 * length:
            direction = "wandering (no net drift; typical of camera moves)"
        else:
            direction = direction_label(dx / GRID_COLS, dy / GRID_ROWS)
        paths.append({
            "segment": seg["id"],
            "class": seg["class"],
            "t0": seg["t0"], "t1": seg["t1"],
            "points": pts,
            "path_length": round(length, 2),          # in grid units
            "net_displacement": round(net, 2),
            "direction": direction,
        })
    return paths


# --- reports ----------------------------------------------------------------

def write_review_md(work: Path, source: str, meta: dict, fps_used: float,
                    frames: list[dict], segments: list[dict], cuts: list[dict],
                    kept: list[dict], dups: list[dict], alerts: list[dict],
                    paths: list[dict], sheets: list[dict], notes: list[str]) -> Path:
    lines = [
        "# Video Review - coverage report",
        "",
        f"- Source: {source}",
        f"- Duration: {fmt_time(meta.get('duration_seconds', 0))}  "
        f"({meta.get('width')}x{meta.get('height')}, native {meta.get('fps', 0):.2f} fps)",
        f"- Frames analyzed: {len(frames)} at {fps_used:.2f} fps "
        "(every sampled frame is measured; none skipped silently)",
        f"- Frames kept for visual inspection: {len(kept)} "
        f"({len(dups)} near-duplicates dropped, all listed below)",
        f"- Segments: {len(segments)}  |  hard cuts: {len(cuts)}  |  "
        f"region alerts: {len(alerts)}",
        "",
        "Any exact original frame can still be pulled at full quality:",
        "`python3 video_review.py SOURCE --frame-at SS.mmm --frame-out out.jpg`",
        "",
        "## Segments",
        "",
        "| # | range | dur | class | mean | peak | analyzed | kept |",
        "|---|-------|-----|-------|------|------|----------|------|",
    ]
    kept_per = {}
    for k in kept:
        kept_per[k["segment"]] = kept_per.get(k["segment"], 0) + 1
    for s in segments:
        lines.append(
            f"| {s['id']} | {fmt_time(s['t0'])}-{fmt_time(s['t1'])} | "
            f"{s['duration']:.1f}s | {s['class']} | {s['mean_score']:.2f} | "
            f"{s['peak_score']:.1f} | {s['frames_analyzed']} | "
            f"{kept_per.get(s['id'], 0)} |")
    lines += ["", "## Kept frames", "",
              "| # | time | segment | why |",
              "|---|------|---------|-----|"]
    for k in kept:
        lines.append(f"| {k.get('index', '?')} | {fmt_time(k['t'])} | "
                     f"{k['segment'] or '-'} | {k['reason']} |")
    if dups:
        lines += ["", "## Dropped near-duplicates (covered, not lost)", "",
                  "| dropped at | covered by frame | covering range |",
                  "|------------|----------------|----------------|"]
        cov = {k["n"]: k for k in kept}
        for d in dups:
            c = cov.get(d["covered_by"], {})
            lines.append(
                f"| {fmt_time(d['t'])} | #{c.get('index', '?')} "
                f"({fmt_time(d['covered_by_t'])}) | "
                f"{fmt_time(d['covered_by_t'])}-{fmt_time(c.get('covers_until', d['covered_by_t']))} |")
    if alerts:
        lines += ["", "## Region alerts (localized change in a static scene)", "",
                  "| event | range | hits | zone | crop |",
                  "|-------|-------|------|------|------|"]
        for i, ev in enumerate(alerts, 1):
            lines.append(
                f"| {i} | {fmt_time(ev['t0'])}-{fmt_time(ev['t1'])} | "
                f"{ev['hits']} | {ev['zone']} | {ev.get('crop_path', '-')} |")
    if paths:
        lines += ["", "## Motion paths", "",
                  "| segment | class | range | path len | net move | direction | overlay |",
                  "|---------|-------|-------|----------|----------|-----------|---------|"]
        for p in paths:
            lines.append(
                f"| {p['segment']} | {p['class']} | "
                f"{fmt_time(p['t0'])}-{fmt_time(p['t1'])} | "
                f"{p['path_length']:.1f} | {p['net_displacement']:.1f} | "
                f"{p['direction']} | {p.get('overlay', '-')} |")
    lines += ["", "## Files", ""]
    for s in sheets:
        lines.append(f"- sheet: {s['path']}")
    lines.append(f"- timeline: {work / 'timeline.png'}")
    if notes:
        lines += ["", "## Notes"] + [f"- {n}" for n in notes]
    lines += [
        "",
        "## Honest limits",
        "",
        "- Motion score is mean luminance difference at small size: fades, fog, "
        "lighting shifts and noise also read as motion; very dark motion can "
        "read low.",
        "- aHash dedup compares global appearance: a frame with a small but "
        "important change can hash like its neighbor. Region alerts exist to "
        "catch exactly that case; inspect them before trusting a hold.",
        "- Segment classes describe measured motion, not meaning. Judge the "
        "kept frames, timeline and crops before concluding anything.",
    ]
    md = work / "review.md"
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md


def trim_video(video: Path, start: float | None, end: float | None, out: Path) -> Path:
    """Re-encode a time range (frame-accurate) for per-side intro exclusion."""
    if start is None and end is None:
        return video
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(video)]
    if end:
        cmd += ["-t", f"{max(0.1, end - (start or 0.0)):.3f}"]
    cmd += ["-map", "0:v:0", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "20", "-pix_fmt", "yuv420p", str(out)]
    run(cmd)
    return out


# --- orchestration ----------------------------------------------------------

def review_one(video: Path, work: Path, args, label: str = "",
               trim_offset: float = 0.0) -> dict:
    """Full single-video review. Returns the review data dict."""
    import vr_render
    work.mkdir(parents=True, exist_ok=True)
    meta = probe(video)
    duration = meta["duration_seconds"]
    frames, fps_used, note = analyze_frames(
        video, work, args.analyze_fps, args.max_analyzed, duration, meta["fps"])
    notes = [note] if note else []
    segments, cuts = segment_frames(frames)
    kept = select_frames(frames, segments, cuts, args.max_frames)
    kept, dups = dedupe_kept(kept, frames)
    kept = extract_kept(video, kept, work / "frames", width=args.frame_width)
    alerts = extract_alert_crops(
        video, region_alerts(frames), work / "crops",
        meta["width"], meta["height"])
    paths = segment_paths(frames, segments)

    # path overlays on the kept frame nearest each segment midpoint
    for p in paths:
        mid = (p["t0"] + p["t1"]) / 2
        base = min(kept, key=lambda k: abs(k["t"] - mid), default=None)
        if base:
            overlay = work / "paths" / f"seg_{p['segment']:02d}_path.jpg"
            overlay.parent.mkdir(exist_ok=True)
            vr_render.draw_path_overlay(
                Path(base["path"]), p["points"], overlay,
                label=f"seg {p['segment']} {p['class']} path")
            p["overlay"] = str(overlay.resolve())

    timeline = vr_render.draw_timeline(
        frames, segments, cuts, kept, alerts, work / "timeline.png")
    sheets = vr_render.build_contact_sheets(
        kept, work / "sheets",
        cols=args.sheet_cols, rows=args.sheet_rows,
        thumb_w=args.sheet_thumb_width,
        label_fn=lambda f: (f"#{f.get('index', 0):02d}  {fmt_time(f['t'])}  "
                            f"s{f['segment'] or '-'} {f['reason']}"))
    review_md = write_review_md(
        work, str(video), meta, fps_used, frames, segments, cuts, kept, dups,
        alerts, paths, sheets, notes)
    meta = dict(meta)
    meta["trim_offset"] = trim_offset
    data = {
        "video": str(video), "meta": meta, "fps_analyzed": fps_used,
        "frames_analyzed": len(frames), "segments": segments, "cuts": cuts,
        "kept": kept, "duplicates": dups, "alerts": alerts, "paths": paths,
        "sheets": sheets, "timeline": timeline, "review_md": str(review_md),
        "notes": notes, "frames": frames,
    }
    (work / "review.json").write_text(json.dumps(
        {k: v for k, v in data.items() if k != "frames"},
        indent=2, default=str), encoding="utf-8")
    return data


def seg_rep_frame(review: dict, seg: dict) -> dict | None:
    """The single representative frame for a segment: nearest kept frame to
    the midpoint (falling back to analyzed frames). Display AND similarity
    both use this frame so a pair can never show one image and score another."""
    mid = (seg["t0"] + seg["t1"]) / 2
    pool = review["kept"] or review["frames"]
    return min(pool, key=lambda r: abs(r["t"] - mid), default=None)


def seg_rep_hash(review: dict, seg: dict) -> int | None:
    f = seg_rep_frame(review, seg)
    if not f:
        return None
    if "hash" in f:
        return f["hash"]
    n = f.get("n")
    if n is not None and 0 <= n < len(review["frames"]):
        return review["frames"][n]["hash"]
    fr = min(review["frames"], key=lambda r: abs(r["t"] - f["t"]), default=None)
    return fr["hash"] if fr else None


def _frames_in_seg(review: dict, seg: dict) -> list[dict]:
    return [f for f in review.get("frames", [])
            if seg["t0"] - 1e-6 <= f["t"] <= seg["t1"] + 1e-6]


def _src_span(review: dict, seg: dict) -> tuple[float, float]:
    off = review["meta"].get("trim_offset", 0.0)
    return seg["t0"] + off, seg["t1"] + off


def _nearest_frame(review: dict, src_t: float) -> dict | None:
    """Analyzed frame nearest a SOURCE timestamp (trim offset applied)."""
    off = review["meta"].get("trim_offset", 0.0)
    local = src_t - off
    return min(review["frames"], key=lambda f: abs(f["t"] - local),
               default=None)


def verify_pair(ra: dict, rb: dict, sa: dict, sb: dict,
                samples: int = 6) -> tuple[bool, float, float]:
    """Temporal-consistency check for an aligned segment pair.

    When either side was trimmed, source time is alignment authority: the
    pair is sampled across the SOURCE-TIME OVERLAP of the two segments,
    comparing frames at the same source moment on both sides; no overlap
    means rejection. Without trim information, each segment is sampled
    across its own span (content evidence only). Returns
    (accepted, median_sim, consistent_frac).
    """
    off_a = ra["meta"].get("trim_offset", 0.0)
    off_b = rb["meta"].get("trim_offset", 0.0)
    strict = bool(off_a or off_b)
    fa, fb = _frames_in_seg(ra, sa), _frames_in_seg(rb, sb)
    if not fa or not fb:
        return False, 0.0, 0.0
    sims = []
    if strict:
        a0, a1 = _src_span(ra, sa)
        b0, b1 = _src_span(rb, sb)
        ov0, ov1 = max(a0, b0), min(a1, b1)
        if ov1 - ov0 < 0.1:
            return False, 0.0, 0.0
        for i in range(samples):
            src = ov0 + (i + 0.5) / samples * (ov1 - ov0)
            ka = _nearest_frame(ra, src)
            kb = _nearest_frame(rb, src)
            if ka is None or kb is None:
                continue
            sims.append(1 - hamming(ka["hash"], kb["hash"]) / 256)
    else:
        for i in range(samples):
            rel = (i + 0.5) / samples
            ta = sa["t0"] + rel * (sa["t1"] - sa["t0"])
            tb = sb["t0"] + rel * (sb["t1"] - sb["t0"])
            ka = min(fa, key=lambda f: abs(f["t"] - ta))
            kb = min(fb, key=lambda f: abs(f["t"] - tb))
            sims.append(1 - hamming(ka["hash"], kb["hash"]) / 256)
    if not sims:
        return False, 0.0, 0.0
    sims.sort()
    med = sims[len(sims) // 2]
    frac = sum(1 for x in sims if x >= 0.72) / len(sims)
    return med >= 0.80 and frac >= 0.6, round(med, 3), round(frac, 2)


def align_segments(a: dict, b: dict, mode: str,
                   anchors: list[tuple[int, int]]) -> list[tuple]:
    """Pair segments across videos. Returns list of (seg_a|None, seg_b|None).

    auto: greedy best-match by representative-frame perceptual similarity
    (>= 0.55), honouring forced anchors; unmatched segments stay explicit.
    order: legacy index pairing.
    """
    seg_a, seg_b = a["segments"], b["segments"]
    if mode == "order":
        pairs = [(seg_a[i] if i < len(seg_a) else None,
                  seg_b[i] if i < len(seg_b) else None)
                 for i in range(max(len(seg_a), len(seg_b)))]
        return pairs
    ha = {s["id"]: seg_rep_hash(a, s) for s in seg_a}
    hb = {s["id"]: seg_rep_hash(b, s) for s in seg_b}
    used_a, used_b, chosen = set(), set(), []
    for aid, bid in anchors:
        sa = next((s for s in seg_a if s["id"] == aid), None)
        sb = next((s for s in seg_b if s["id"] == bid), None)
        if sa and sb:
            chosen.append((sa, sb))
            used_a.add(aid)
            used_b.add(bid)
    sims = []
    for sa in seg_a:
        if sa["id"] in used_a:
            continue
        for sb in seg_b:
            if sb["id"] in used_b:
                continue
            if ha[sa["id"]] is None or hb[sb["id"]] is None:
                continue
            sim = 1 - hamming(ha[sa["id"]], hb[sb["id"]]) / 256
            sims.append((sim, sa, sb))
    rejected = []
    sim_lookup = {(x["id"], y["id"]): v for v, x, y in sims}
    for sim, sa, sb in sorted(sims, key=lambda x: -x[0]):
        if sim < 0.55:
            break
        if sa["id"] in used_a or sb["id"] in used_b:
            continue
        # ambiguity rejection: a near-tied alternative means the content
        # evidence cannot resolve this pairing - require anchors instead
        ambiguous = any(
            v >= sim - 0.05
            for (x, y), v in sim_lookup.items()
            if (x == sa["id"] or y == sb["id"])
            and (x, y) != (sa["id"], sb["id"])
            and x not in used_a and y not in used_b)
        ok, med, frac = verify_pair(a, b, sa, sb)
        if ambiguous or not ok:
            rejected.append({"a_seg": sa["id"], "b_seg": sb["id"],
                             "rep_similarity": round(sim, 3),
                             "median_similarity": med,
                             "consistent_fraction": frac,
                             "reason": "ambiguous" if ambiguous and ok
                                       else "inconsistent"})
            continue
        chosen.append((sa, sb, sim))
        used_a.add(sa["id"])
        used_b.add(sb["id"])
    # normalize anchor tuples to 3 fields
    norm = [(sa, sb, None) if len(t) == 2 else t for t in chosen]
    pairs = sorted(norm, key=lambda t: t[0]["id"])
    align_segments.last_rejected = rejected
    for sa in seg_a:
        if sa["id"] not in used_a:
            pairs.append((sa, None, None))
    for sb in seg_b:
        if sb["id"] not in used_b:
            pairs.append((None, sb, None))
    return pairs


def compare_reviews(a: dict, b: dict, work: Path, mode: str = "auto",
                    anchors: list[tuple[int, int]] | None = None) -> dict:
    """Align reference (a) and candidate (b) by content or given anchors."""
    import vr_render
    align_segments.last_rejected = []
    aligned = align_segments(a, b, mode, anchors or [])
    rejected = getattr(align_segments, "last_rejected", [])
    pairs = []
    for i, (sa, sb, _forced_sim) in enumerate(aligned):
        pair = {"pair": i + 1}

        # Representative moment: source-time overlap midpoint when either
        # side was trimmed (same source moment on both sides), else each
        # segment's own midpoint.
        src_mid = None
        if sa and sb and (a["meta"].get("trim_offset") or
                          b["meta"].get("trim_offset")):
            a0, a1 = _src_span(a, sa)
            b0, b1 = _src_span(b, sb)
            ov0, ov1 = max(a0, b0), min(a1, b1)
            if ov1 > ov0:
                src_mid = (ov0 + ov1) / 2

        def rep(review, seg, prefix):
            if not seg:
                return
            off = review["meta"].get("trim_offset", 0.0)
            if src_mid is not None:
                # Extract the exact shared source moment so both sides of the
                # sheet show the same instant, not each side's nearest kept
                # frame (dedup sparsity would otherwise shift the display).
                local = src_mid - off
                repdir = work / "compare" / "reps"
                repdir.mkdir(parents=True, exist_ok=True)
                rp = repdir / f"pair{i + 1}_{prefix}_{local:.3f}s.jpg"
                if extract_frame(Path(review["video"]), local, rp):
                    pair[prefix + "_path"] = str(rp.resolve())
                    pair[prefix + "_t"] = round(local, 3)
                    pair[prefix + "_t_src"] = round(local + off, 3)
                    k = None
                else:
                    k = seg_rep_frame(review, seg)
            else:
                k = seg_rep_frame(review, seg)
            if src_mid is None and k:
                pair[prefix + "_path"] = k.get("path")
                pair[prefix + "_t"] = k["t"]
                pair[prefix + "_t_src"] = round(k["t"] + off, 3)
            pair[prefix + "_seg"] = seg["id"]
            pair[prefix + "_class"] = seg["class"]
            pair[prefix + "_dur"] = seg["duration"]

        rep(a, sa, "a")
        rep(b, sb, "b")
        if sa and sb and pair.get("a_t_src") is not None \
                and pair.get("b_t_src") is not None:
            pair["map_err"] = round(abs(pair["a_t_src"] - pair["b_t_src"]), 3)
        if sa and sb:
            ha, hb2 = seg_rep_hash(a, sa), seg_rep_hash(b, sb)
            if ha is not None and hb2 is not None:
                pair["similarity"] = round(1 - hamming(ha, hb2) / 256, 3)
            else:
                pair["similarity"] = None
            pair["dur_delta"] = round(sb["duration"] - sa["duration"], 3)
            if pair["similarity"] is not None and pair["similarity"] < 0.9:
                pair["content_note"] = ("sustained segment similarity <90% - "
                                        "inspect sheet; scene-level match is "
                                        "not frame equivalence")
        pairs.append(pair)

    sheets = vr_render.build_compare_sheets(pairs, work / "compare")
    md = work / "compare.md"
    lines = [
        "# Video Review - reference vs candidate", "",
        f"- Reference: {a['video']} ({len(a['segments'])} segments)",
        f"- Candidate: {b['video']} ({len(b['segments'])} segments)",
        f"- Alignment: {mode}"
        + (" (forced anchors honored, NOT verified)" if anchors else "")
        + ". Unmatched segments are listed with a dash. "
        "Similarity is a global perceptual hash of representative frames: a "
        "coarse appearance check between aligned actions, never proof of "
        "equivalence or quality. Judge differences from the sheets.", "",
        "Score meaning: the similarity/verdict measures SCENE-LEVEL perceptual "
        "similarity sustained across the segment, not frame or pixel "
        "equivalence; a same-scene pair can still contain regressions, which "
        "is what the sheets are for. `t src` columns map each representative "
        "frame back to original source seconds when a side was trimmed.", "",
        "| pair | ref seg | cand seg | similarity | ref t src | cand t src | map err | dur diff | note |",
        "|------|---------|----------|------------|-----------|------------|---------|----------|------|",
    ]
    if rejected:
        lines += ["", "### Rejected candidate pairs (failed temporal-consistency check)",
                  "",
                  "These had a similar-looking representative frame but did not stay "
                  "similar across the segment, so they are NOT treated as the same action.",
                  "",
                  "| ref seg | cand seg | rep similarity | median similarity | consistent fraction | reason |",
                  "|---------|----------|----------------|-------------------|---------------------|--------|"]
        for r in rejected:
            lines.append(f"| {r['a_seg']} | {r['b_seg']} | "
                         f"{r['rep_similarity']*100:.0f}% | "
                         f"{r['median_similarity']*100:.0f}% | "
                         f"{r['consistent_fraction']*100:.0f}% | "
                         f"{r.get('reason', 'inconsistent')} |")
        lines.append("")
    for p in pairs:
        sim = f"{p['similarity'] * 100:.0f}%" if p.get("similarity") is not None else "-"
        ats = f"{p['a_t_src']:.2f}" if p.get("a_t_src") is not None else "-"
        bts = f"{p['b_t_src']:.2f}" if p.get("b_t_src") is not None else "-"
        me = f"{p['map_err']:.2f}s" if p.get("map_err") is not None else "-"
        note = p.get("content_note", "")
        lines.append(
            f"| {p['pair']} | {p.get('a_seg', '-')} | {p.get('b_seg', '-')} | "
            f"{sim} | {ats} | {bts} | {me} | "
            f"{p.get('dur_delta', 0):+.2f}s | {note} |")
    accepted = [p for p in pairs if p.get("a_seg") and p.get("b_seg")]
    if accepted:
        errs = [p["map_err"] for p in accepted if p.get("map_err") is not None]
        lines.append("")
        lines.append(
            f"Accepted {len(accepted)} of "
            f"{max(len(a['segments']), len(b['segments']))} possible pairs.")
        if errs:
            lines.append(
                f"Source-time mapping error: max {max(errs):.3f}s, "
                f"median {sorted(errs)[len(errs)//2]:.3f}s.")
    for s in sheets:
        lines.append(f"- sheet: {s['path']}")
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"pairs": pairs, "sheets": sheets, "compare_md": str(md),
            "rejected": rejected}


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Adaptive motion-aware video review prep")
    ap.add_argument("source", help="Local video path")
    ap.add_argument("--compare", default=None,
                    help="Second video; aligned against SOURCE (the reference)")
    ap.add_argument("--align", choices=["auto", "order"], default="auto",
                    help="auto: match segments by representative-frame "
                         "similarity (default). order: legacy index pairing")
    ap.add_argument("--anchors", default=None,
                    help="Forced action alignment as 'a1:b1,a2:b2' segment IDs")
    ap.add_argument("--ref-start", default=None)
    ap.add_argument("--ref-end", default=None)
    ap.add_argument("--cand-start", default=None)
    ap.add_argument("--cand-end", default=None,
                    help="Trim each side before analysis (SS/MM:SS/HH:MM:SS), "
                         "e.g. to exclude an intro one video lacks")
    ap.add_argument("--out-dir", default=None,
                    help="Output directory (default: temp dir per run)")
    ap.add_argument("--analyze-fps", type=float, default=0.0,
                    help="Sampling rate for analysis; 0 = every native frame")
    ap.add_argument("--max-analyzed", type=int, default=DEFAULT_MAX_ANALYZED,
                    help="Safety cap on analyzed frames; sampling throttles "
                         "down past this and says so. 0 = exhaustive, every "
                         "native frame regardless of length")
    ap.add_argument("--max-frames", type=int, default=DEFAULT_MAX_KEPT,
                    help="Budget of frames kept for visual inspection")
    ap.add_argument("--frame-width", type=int, default=0,
                    help="Kept-frame width in px (0 = original resolution)")
    ap.add_argument("--sheet-cols", type=int, default=4)
    ap.add_argument("--sheet-rows", type=int, default=3)
    ap.add_argument("--sheet-thumb-width", type=int, default=384)
    ap.add_argument("--frame-at", default=None,
                    help="Only pull one full-quality frame at this time "
                         "(SS, MM:SS, HH:MM:SS) and exit")
    ap.add_argument("--frame-out", default=None,
                    help="Output path for --frame-at (default: frame_<t>.jpg)")
    args = ap.parse_args()

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        print(json.dumps({"status": "needs_ffmpeg",
                          "message": "ffmpeg and ffprobe are required"}))
        return 2

    source = Path(args.source).expanduser().resolve()
    if not source.exists():
        print(json.dumps({"status": "error", "message": f"not found: {source}"}))
        return 1

    if args.frame_at is not None:
        t = parse_time(args.frame_at)
        out = Path(args.frame_out) if args.frame_out else Path(f"frame_{t:.3f}s.jpg")
        ok = extract_frame(source, t, out)
        print(json.dumps({"status": "ready" if ok else "error",
                          "frame": str(out.resolve()) if ok else None}))
        return 0 if ok else 1

    work = (Path(args.out_dir).expanduser().resolve() if args.out_dir
            else Path(tempfile.mkdtemp(prefix="video-review-")))
    try:
        ref_start = parse_time(args.ref_start) if args.compare else None
        ref_end = parse_time(args.ref_end) if args.compare else None
        cand_start = parse_time(args.cand_start) if args.compare else None
        cand_end = parse_time(args.cand_end) if args.compare else None
        vid_a = trim_video(source, ref_start, ref_end, work / "ref_trim.mp4")
        a = review_one(vid_a, work / "a" if args.compare else work, args,
                       trim_offset=ref_start or 0.0)
        result = {"status": "ready", "workdir": str(work),
                  "review_md": a["review_md"], "timeline": a["timeline"],
                  "sheets": [s["path"] for s in a["sheets"]],
                  "frames_analyzed": a["frames_analyzed"],
                  "frames_kept": len(a["kept"]),
                  "segments": len(a["segments"]), "cuts": len(a["cuts"]),
                  "region_alerts": len(a["alerts"]), "notes": a["notes"]}
        if args.compare:
            other = Path(args.compare).expanduser().resolve()
            if not other.exists():
                raise RuntimeError(f"compare video not found: {other}")
            other = trim_video(other, cand_start, cand_end, work / "cand_trim.mp4")
            b = review_one(other, work / "b", args,
                           trim_offset=cand_start or 0.0)
            anchors = []
            if args.anchors:
                for tok in args.anchors.split(","):
                    x, y = tok.split(":")
                    anchors.append((int(x), int(y)))
            cmp_result = compare_reviews(a, b, work, mode=args.align,
                                         anchors=anchors)
            result["compare"] = {
                "pairs": len(cmp_result["pairs"]),
                "sheets": [s["path"] for s in cmp_result["sheets"]],
                "compare_md": cmp_result["compare_md"],
            }
            result["candidate"] = {
                "review_md": b["review_md"], "timeline": b["timeline"],
                "frames_kept": len(b["kept"]),
            }
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "error", "message": str(exc),
                          "workdir": str(work)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
