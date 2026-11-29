#!/usr/bin/env python3
"""Rendering helpers for video_review: timeline, motion paths, contact sheets.

Pillow only. All images are evidence artifacts for the caller to inspect.
"""
from __future__ import annotations

import math
from pathlib import Path

GRID_COLS, GRID_ROWS = 32, 18  # keep in sync with video_review

CLASS_COLOR = {
    "still": (32, 34, 38),
    "low": (30, 58, 40),
    "medium": (74, 58, 22),
    "high": (88, 32, 32),
}


def fmt_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    total_ms = int(round(seconds * 1000))
    total_s, ms = divmod(total_ms, 1000)
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}.{ms:03d}"
    return f"{m:02d}:{s:02d}.{ms:03d}"


def _fonts():
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=16)
    except TypeError:
        return ImageFont.load_default()


def draw_timeline(frames, segments, cuts, kept, alerts, out_path: Path,
                  width: int = 1600) -> str:
    """One-image motion overview: class bands, motion curve, kept/cut/alert marks."""
    from PIL import Image, ImageDraw
    font = _fonts()
    height = 300
    top, band_h, curve_h, mark_h, axis_h = 34, 26, 160, 40, 30
    curve_y = top + band_h
    mark_y = curve_y + curve_h
    img = Image.new("RGB", (width, height), (16, 17, 20))
    dr = ImageDraw.Draw(img)

    if not frames:
        img.save(out_path)
        return str(out_path)
    t_end = max(frames[-1]["t"], 0.001)

    def x(t):
        return int(8 + (width - 16) * t / t_end)

    # segment class bands
    for seg in segments:
        dr.rectangle((x(seg["t0"]), top, x(seg["t1"]), top + band_h),
                     fill=CLASS_COLOR[seg["class"]])
        if x(seg["t1"]) - x(seg["t0"]) > 40:
            dr.text((x(seg["t0"]) + 4, top + 6),
                    f"{seg['id']}:{seg['class']}", fill=(230, 230, 230), font=font)
    # motion curve (sqrt scale so small motion stays visible)
    p95 = sorted(f["score"] for f in frames)[int(0.95 * (len(frames) - 1))] or 1.0
    ceil = max(p95, 1.0)
    pts = [(x(f["t"]), curve_y + curve_h - 4 -
            int((curve_h - 10) * math.sqrt(min(f["score"], ceil) / ceil)))
           for f in frames]
    dr.line(pts, fill=(235, 235, 235), width=1)
    # cuts
    for c in cuts:
        dr.line((x(c["t"]), top, x(c["t"]), mark_y + 6), fill=(220, 60, 60), width=2)
    # kept frame markers
    for k in kept:
        dr.line((x(k["t"]), mark_y + 8, x(k["t"]), mark_y + 24),
                fill=(90, 200, 120), width=2)
    # region alerts
    for ev in alerts:
        cx = x(ev["mid_t"])
        dr.ellipse((cx - 5, mark_y + 26, cx + 5, mark_y + 36),
                   outline=(240, 170, 60), width=2)
    # axis
    step = max(1, round(t_end / 12))
    t = 0.0
    while t <= t_end + 0.01:
        dr.text((x(t) + 2, mark_y + mark_h - 4), fmt_time(t),
                fill=(180, 180, 180), font=font)
        t += step
    dr.text((8, 6), "bands: still/dark, low/green, medium/amber, high/red | "
                    "curve: motion | red line: cut | green tick: kept frame | "
                    "orange circle: region alert", fill=(160, 160, 160), font=font)
    img.save(out_path)
    return str(out_path)


def draw_path_overlay(base_image: Path, points, out_path: Path, label: str = "") -> str:
    """Draw the motion-centroid polyline over a full-res frame."""
    from PIL import Image, ImageDraw
    font = _fonts()
    img = Image.open(base_image).convert("RGB")
    dr = ImageDraw.Draw(img)
    w, h = img.size
    step = max(1, len(points) // 60)  # subsample: long flights get noisy
    pts = [((cx + 0.5) / GRID_COLS * w, (cy + 0.5) / GRID_ROWS * h, t)
           for cx, cy, t in points[::step]]
    if points and (points[-1] is not points[::step][-1]):
        cx, cy, t = points[-1]
        pts.append(((cx + 0.5) / GRID_COLS * w, (cy + 0.5) / GRID_ROWS * h, t))
    if len(pts) < 2:
        img.save(out_path)
        return str(out_path)
    n = len(pts)
    for i in range(1, n):
        f = i / (n - 1)
        color = (int(80 + 175 * f), int(200 - 160 * f), int(255 - 175 * f))
        dr.line((pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1]),
                fill=color, width=max(3, w // 250))
    r = max(6, w // 120)
    dr.ellipse((pts[0][0] - r, pts[0][1] - r, pts[0][0] + r, pts[0][1] + r),
               outline=(90, 220, 120), width=3)
    dr.ellipse((pts[-1][0] - r, pts[-1][1] - r, pts[-1][0] + r, pts[-1][1] + r),
               outline=(240, 80, 80), width=3)
    if label:
        dr.rectangle((8, 8, 8 + 11 * len(label) + 12, 40), fill=(0, 0, 0))
        dr.text((16, 14), label, fill=(255, 255, 255), font=font)
    img.save(out_path, quality=90)
    return str(out_path)


def build_contact_sheets(frames, out_dir: Path, cols: int = 4, rows: int = 3,
                         thumb_w: int = 384, label_fn=None) -> list[dict]:
    """Timestamped contact sheets; label_fn(rec) customizes the caption."""
    from PIL import Image, ImageDraw
    font = _fonts()
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("sheet_*.jpg"):
        f.unlink()
    per_sheet = cols * rows
    sheets = []
    for sheet_idx in range(math.ceil(len(frames) / per_sheet)):
        chunk = frames[sheet_idx * per_sheet:(sheet_idx + 1) * per_sheet]
        opened, max_h = [], 0
        for f in chunk:
            img = Image.open(f["path"]).convert("RGB")
            ratio = thumb_w / img.width
            hh = max(1, int(round(img.height * ratio)))
            opened.append((f, img.resize((thumb_w, hh))))
            max_h = max(max_h, hh)
        label_h = 34
        cell_h = max_h + label_h
        canvas = Image.new("RGB", (cols * thumb_w, rows * cell_h), (10, 10, 10))
        dr = ImageDraw.Draw(canvas)
        refs = []
        for j, (f, img) in enumerate(opened):
            r, c = divmod(j, cols)
            x, y = c * thumb_w, r * cell_h
            canvas.paste(img, (x, y))
            label = label_fn(f) if label_fn else (
                f"#{sheet_idx * per_sheet + j + 1:02d}  {fmt_time(f['t'])}  "
                f"{f.get('reason', '')}")
            dr.rectangle((x, y + max_h, x + thumb_w, y + cell_h), fill=(10, 10, 10))
            dr.text((x + 8, y + max_h + 8), label, fill=(240, 240, 240), font=font)
            refs.append({"global_index": sheet_idx * per_sheet + j + 1,
                         "timestamp_seconds": f["t"], "frame_path": f["path"]})
        sheet_path = out_dir / f"sheet_{sheet_idx + 1:02d}.jpg"
        canvas.save(sheet_path, "JPEG", quality=88, optimize=True)
        sheets.append({"path": str(sheet_path.resolve()), "frames": refs})
    return sheets


def build_compare_sheets(pairs, out_dir: Path, thumb_w: int = 384,
                         rows_per_sheet: int = 4) -> list[dict]:
    """Side-by-side reference/candidate sheets, one row per aligned segment."""
    from PIL import Image, ImageDraw
    font = _fonts()
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("compare_*.jpg"):
        f.unlink()
    sheets = []
    for sheet_idx in range(math.ceil(len(pairs) / rows_per_sheet)):
        chunk = pairs[sheet_idx * rows_per_sheet:(sheet_idx + 1) * rows_per_sheet]
        opened, max_h = [], 0
        for pair in chunk:
            imgs = []
            for side in ("a", "b"):
                p = pair.get(side + "_path")
                if p:
                    img = Image.open(p).convert("RGB")
                    ratio = thumb_w / img.width
                    hh = max(1, int(round(img.height * ratio)))
                    imgs.append(img.resize((thumb_w, hh)))
                    max_h = max(max_h, hh)
                else:
                    imgs.append(None)
            opened.append((pair, imgs))
        label_h = 52
        cell_h = max_h + label_h
        canvas = Image.new("RGB", (2 * thumb_w, rows_per_sheet * cell_h), (10, 10, 10))
        dr = ImageDraw.Draw(canvas)
        for j, (pair, imgs) in enumerate(opened):
            y = j * cell_h
            for c, img in enumerate(imgs):
                x = c * thumb_w
                if img is not None:
                    canvas.paste(img, (x, y))
                else:
                    dr.rectangle((x, y, x + thumb_w, y + max_h), fill=(40, 20, 20))
                    dr.text((x + 12, y + max_h // 2), "no matching segment",
                            fill=(230, 140, 140), font=font)
            line1 = (f"pair {pair['pair']}  ref seg {pair.get('a_seg') or '-'}  "
                     f"cand seg {pair.get('b_seg') or '-'}  "
                     f"similarity "
                     + (f"{pair['similarity'] * 100:.0f}%"
                        if pair.get('similarity') is not None else "n/a"))
            line2 = (f"ref {fmt_time(pair.get('a_t', 0))} ({pair.get('a_class', '-')})  |  "
                     f"cand {fmt_time(pair.get('b_t', 0))} ({pair.get('b_class', '-')})  |  "
                     f"dur diff {pair.get('dur_delta', 0):+.2f}s")
            dr.rectangle((0, y + max_h, 2 * thumb_w, y + cell_h), fill=(10, 10, 10))
            dr.text((8, y + max_h + 6), line1, fill=(240, 240, 240), font=font)
            dr.text((8, y + max_h + 26), line2, fill=(170, 170, 170), font=font)
        sheet_path = out_dir / f"compare_{sheet_idx + 1:02d}.jpg"
        canvas.save(sheet_path, "JPEG", quality=88, optimize=True)
        sheets.append({"path": str(sheet_path.resolve()),
                       "pairs": [p["pair"] for p in chunk]})
    return sheets
