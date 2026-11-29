#!/usr/bin/env python3
"""Tests for video_review: synthetic clips with known motion must be found.

Generates clips with ffmpeg (hold, slow move, fast move, hard cuts, blinking
region, duplicate holds), runs the pipeline, asserts on structure. Also unit
tests pure functions. Exits non-zero on failure.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import video_review as vr  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def make_clip(path: Path):
    """12s: 0-3 hold+blinking square, cut at 3, 3-8 slow box, cut at 8, 8-12 fast box."""
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "color=c=0x202020:s=640x360:r=30:d=12",
        "-f", "lavfi", "-i", "color=c=blue:s=80x80:r=30:d=12",
        "-f", "lavfi", "-i", "color=c=green:s=100x100:r=30:d=12",
        "-filter_complex",
        "[0:v]drawbox=x=560:y=40:w=24:h=24:c=red:t=fill:enable='lt(mod(t\\,1)\\,0.25)',"
        "drawbox=x=0:y=0:w=640:h=360:c=0x804030:t=fill:enable='gte(t\\,3)',"
        "drawbox=x=0:y=0:w=640:h=360:c=0xC0C0C0:t=fill:enable='gte(t\\,8)'[bg];"
        "[bg][1:v]overlay=x='-80+150*(t-3)':y=200:enable='gte(t,3)*lt(t,8)'[v1];"
        "[v1][2:v]overlay=x='-100+300*(t-8)':y=100:enable='gte(t,8)'[out]",
        "-map", "[out]", "-c:v", "libx264", "-preset", "fast", "-crf", "20",
        "-pix_fmt", "yuv420p", str(path),
    ]
    subprocess.run(cmd, check=True)


def test_units():
    print("unit tests")
    check("classify still", vr.classify(0.2) == "still")
    check("classify high", vr.classify(50) == "high")
    check("hamming identical", vr.hamming(0b1010, 0b1010) == 0)
    check("hamming bits", vr.hamming(0b1010, 0b1111) == 2)
    frames = [{"n": i, "t": float(i), "score": s, "cells": bytes(576),
               "cells_a": bytes(576), "hash": i, "cx": -1, "cy": -1}
              for i, s in enumerate([0, 1, 2, 3, 4, 5])]
    seg = {"id": 1, "i0": 0, "i1": 5, "t0": 0, "t1": 5, "duration": 5,
           "class": "medium"}
    picked = vr.pick_in_segment(frames, seg, 3)
    check("pick respects quota", len(picked) <= 3, str(picked))
    check("pick sorted unique", picked == sorted(set(picked)))
    still = dict(seg, **{"class": "still"})
    check("still picks one", len(vr.pick_in_segment(frames, still, 1)) == 1)
    check("fmt_time", vr.fmt_time(65.5) == "01:05.500")
    check("parse_time", vr.parse_time("1:05") == 65.0)

    # dedupe: near-identical frames in one segment collapse with a record
    same = 0b1010101010101010
    fr = [{"n": i, "t": float(i), "score": 0.5, "cells": bytes(576),
           "cells_a": bytes(576), "hash": same, "cx": -1, "cy": -1}
          for i in range(4)]
    fr[3]["hash"] = same ^ ((1 << 200) - 1)  # last one clearly different
    kept = [{"n": i, "t": float(i), "segment": 1, "reason": "low"}
            for i in range(4)]
    out, dups = vr.dedupe_kept(kept, fr)
    check("dedupe drops near-identical", len(out) == 2 and len(dups) == 2,
          f"kept={len(out)} dups={len(dups)}")
    check("dedupe records coverage", dups and "covered_by" in dups[0]
          and out[0].get("covers_until") == 2.0, str(out[:1]))
    kept2 = [{"n": i, "t": float(i), "segment": 1, "reason": r}
             for i, r in enumerate(["low", "cut-in", "low", "low"])]
    out2, dups2 = vr.dedupe_kept(kept2, fr)
    check("dedupe never drops cut frames",
          any(k["reason"] == "cut-in" for k in out2), str(out2))


def test_pipeline():
    print("pipeline tests (synthetic clip)")
    if not shutil.which("ffmpeg"):
        print("  skip: no ffmpeg")
        return
    tmp = Path(tempfile.mkdtemp(prefix="vr-test-"))
    clip = tmp / "synth.mp4"
    make_clip(clip)
    out = tmp / "out"

    class A:
        analyze_fps = 0.0
        max_analyzed = 6000
        max_frames = 120
        frame_width = 0
        sheet_cols = 4
        sheet_rows = 3
        sheet_thumb_width = 384
    data = vr.review_one(clip, out, A())

    seg_classes = [s["class"] for s in data["segments"]]
    check("three segments", len(data["segments"]) == 3, str(seg_classes))
    check("two cuts at ~3s and ~8s",
          len(data["cuts"]) == 2
          and abs(data["cuts"][0]["t"] - 3.0) < 0.2
          and abs(data["cuts"][1]["t"] - 8.0) < 0.2,
          str([c["t"] for c in data["cuts"]]))
    check("no all-still misread", any(c != "still" for c in seg_classes),
          str(seg_classes))
    check("fast box segment gets frames",
          any(k["segment"] == 3 for k in data["kept"]))
    check("cut boundary frames kept",
          any("cut-in" in k["reason"] for k in data["kept"])
          and any("cut-out" in k["reason"] for k in data["kept"]))
    alerts = data["alerts"]
    check("blinking region flagged",
          any(a["zone"] == "top-right" and a["t0"] < 3.0 for a in alerts),
          str([(a["t0"], a["zone"]) for a in alerts]))
    check("moving box tracked across zones",
          len({a["zone"] for a in alerts if 8.0 <= a["t0"] <= 11.0}) >= 2,
          str([(a["t0"], a["zone"]) for a in alerts]))
    paths = data["paths"]
    east = [p for p in paths if p["segment"] == 3 and p["direction"] == "E"]
    check("fast box path detected heading east", bool(east), str(paths))
    check("timeline written", Path(data["timeline"]).exists())
    check("sheets written", all(Path(s["path"]).exists() for s in data["sheets"]))
    check("review.md lists limits",
          "Honest limits" in Path(data["review_md"]).read_text())
    # frame-at
    exact = tmp / "exact.jpg"
    ok = vr.extract_frame(clip, 10.0, exact)
    check("frame-at extraction", ok and exact.exists())
    shutil.rmtree(tmp, ignore_errors=True)


def main():
    test_units()
    test_pipeline()
    test_known_shift_mapping()
    test_ui_difference_flagged()
    if FAILURES:
        print(f"\n{len(FAILURES)} FAILURES: {FAILURES}")
        return 1
    print("\nall tests passed")
    return 0


def make_ui_clip(path: Path, ui_on: bool):
    """8s scene: slow pan; a green 'control bar' present or absent (UI on/off)."""
    bar = ("drawbox=x=0:y=300:w=640:h=60:c=green:t=fill[bg];"
           if ui_on else "copy[bg];")
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "color=c=0x404040:s=640x360:r=30:d=8",
        "-f", "lavfi", "-i", "color=c=white:s=60x60:r=30:d=8",
        "-filter_complex",
        f"[0:v]{bar}"
        "[bg][1:v]overlay=x='-60+100*t':y=150[out]",
        "-map", "[out]", "-c:v", "libx264", "-preset", "fast", "-crf", "20",
        "-pix_fmt", "yuv420p", str(path),
    ]
    subprocess.run(cmd, check=True)


def _args(**kw):
    class A:
        analyze_fps = 0.0
        max_analyzed = 6000
        max_frames = 120
        frame_width = 0
        sheet_cols = 4
        sheet_rows = 3
        sheet_thumb_width = 384
    for k, v in kw.items():
        setattr(A, k, v)
    return A()


def test_known_shift_mapping():
    """Known 2s trim self-compare: accepted pairs must map to the same
    source moment within frame tolerance, with real coverage."""
    print("known-shift mapping regression")
    if not shutil.which("ffmpeg"):
        print("  skip: no ffmpeg")
        return
    tmp = Path(tempfile.mkdtemp(prefix="vr-shift-"))
    clip = tmp / "synth.mp4"
    make_clip(clip)
    work = tmp / "w"
    work.mkdir()
    a = vr.review_one(clip, work / "a", _args(), trim_offset=0.0)
    trimmed = vr.trim_video(clip, 2.0, None, work / "cand_trim.mp4")
    b = vr.review_one(trimmed, work / "b", _args(), trim_offset=2.0)
    cmp = vr.compare_reviews(a, b, work, mode="auto", anchors=[])
    accepted = [p for p in cmp["pairs"] if p.get("a_seg") and p.get("b_seg")]
    check("accepted pairs exist", len(accepted) >= 2,
          f"accepted={len(accepted)} rejected={cmp.get('rejected')}")
    errs = [p["map_err"] for p in accepted if p.get("map_err") is not None]
    check("mapping error reported", len(errs) == len(accepted),
          str([(p.get('a_t_src'), p.get('b_t_src')) for p in accepted]))
    tol = 2.0 / 30 + 0.35  # ~1 frame at 30fps plus re-encode slack
    check("mapping error within tolerance",
          errs and max(errs) <= tol, f"max={max(errs) if errs else '-'} tol={tol}")
    check("no accepted pair pairs different moments",
          all(p.get("map_err", 99) <= tol for p in accepted),
          str([p.get("map_err") for p in accepted]))


def test_ui_difference_flagged():
    """Same scene, UI bar removed: pair still scene-similar but must carry
    the content-difference note, never a clean equivalence claim."""
    print("ui on/off content-difference regression")
    if not shutil.which("ffmpeg"):
        print("  skip: no ffmpeg")
        return
    tmp = Path(tempfile.mkdtemp(prefix="vr-ui-"))
    on, off = tmp / "on.mp4", tmp / "off.mp4"
    make_ui_clip(on, True)
    make_ui_clip(off, False)
    work = tmp / "w"
    work.mkdir()
    a = vr.review_one(on, work / "a", _args())
    b = vr.review_one(off, work / "b", _args())
    cmp = vr.compare_reviews(a, b, work, mode="auto", anchors=[])
    accepted = [p for p in cmp["pairs"] if p.get("a_seg") and p.get("b_seg")]
    flagged = [p for p in accepted if p.get("content_note")]
    rejected = cmp.get("rejected", [])
    # the invariant: a UI-level difference must never pass as a clean
    # equivalence - either accepted-with-flag or explicitly rejected
    check("UI difference flagged or pair rejected",
          len(flagged) >= 1 or len(rejected) >= 1,
          f"accepted={[(p.get('similarity'), bool(p.get('content_note'))) for p in accepted]} "
          f"rejected={rejected}")


if __name__ == "__main__":
    raise SystemExit(main())
