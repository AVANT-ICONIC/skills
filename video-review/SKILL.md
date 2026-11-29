---
name: video-review
description: Adaptive motion-aware video review for QA, bug hunting and reference-vs-candidate comparison. Use when a video must be checked frame-densely - every frame measured, motion-proportional frame selection, duplicate grouping with timing notes, region alerts for small changes in static scenes, motion timeline and paths, side-by-side comparison sheets. Complements video-watch (question answering, transcripts, pacing); video-review owns coverage and motion evidence.
compatibility: Requires Python 3, ffmpeg/ffprobe and Pillow for the bundled helper. No agent-vendor, paid API or fixed path assumptions. The Markdown workflow also works with equivalent native tools.
---

# Video Review

Prove what a video actually does, frame by frame, without watching every frame by hand.

Use this when the question is "does the motion/UI/animation behave correctly" or "how does the candidate compare to the reference": demo QA, UI animation checks, regression review of a re-render, hunting a visual defect that appears for a few frames. For "what is this video about" or creator/pacing analysis, use video-watch instead.

## Operating law

1. **Analyze every sampled frame by code first.** The helper measures motion for every frame at the sampling rate (default: native frame rate). No frame range is silently skipped; if sampling is throttled for length, the report says so.
2. **Motion decides density.** Static holds collapse to one frame; slow segments get a few; heavy motion gets many. Cuts always keep both boundary frames. Near-duplicates are dropped but recorded with the time range they covered - nothing vanishes without a note.
3. **Small changes get their own lane.** A blinking control or creeping element inside a static frame does not survive global averaging, so region alerts flag localized change with time range, screen zone and a zoomed crop.
4. **Inspect the images, not just the JSON.** Timeline, contact sheets, path overlays and crops are the evidence. Open them with the image tool before concluding. Extraction is not inspection.
5. **Keep original frames reachable.** The coverage report names what was kept, grouped or dropped, and `--frame-at SS.mmm` pulls any exact original frame at full quality on demand.

## Helper usage

```bash
python3 video-review/scripts/video_review.py /path/to/video.mp4 --out-dir /path/to/run
python3 video-review/scripts/video_review.py REFERENCE.mp4 --compare CANDIDATE.mp4 --out-dir /path/to/cmp
python3 video-review/scripts/video_review.py video.mp4 --frame-at 12.467 --frame-out exact.jpg
```

Outputs in the run directory:

- `timeline.png` - one-image motion overview: segment class bands, motion curve, cuts, kept-frame ticks, region-alert markers.
- `sheets/sheet_NN.jpg` - timestamped contact sheets of the kept frames (default 4x3 tiles).
- `frames/` - every kept frame as an individual full image.
- `crops/` - zoomed crops for region alerts.
- `paths/` - motion-centroid overlays for moving segments. A wandering path with no net drift is typical for camera moves; a clean line indicates actual object travel.
- `review.md` / `review.json` - coverage report: frames analyzed vs kept, segment table with classes and durations, dropped duplicates with their covered ranges, alerts, honest limits.
- With `--compare`: `compare/compare_NN.jpg` side-by-side sheets plus `compare.md`, segments are aligned by content (`--align auto`, default) or legacy index order (`--align order`). Force known action pairs with `--anchors a1:b1,a2:b2` (segment IDs) and exclude intros with `--ref-start/--ref-end/--cand-start/--cand-end`. Unmatched segments appear with a dash. The similarity score is a global perceptual hash of representative frames between aligned actions - a coarse appearance check, never proof of equivalence or fidelity. Verify alignment on the sheets before trusting any pairing.

Key flags: `--analyze-fps` (0 = every native frame), `--max-analyzed` (safety cap; 0 = exhaustive, every frame; throttling is reported honestly), `--max-frames` (kept-frame budget, default 120), `--sheet-cols/--sheet-rows` (sheet density), `--frame-width` (0 = original resolution).

## Reading the evidence

Start with `timeline.png` for the motion shape of the whole video: where the holds, moves and cuts are. Then inspect every contact sheet. Zoom `frames/` originals for small text or UI states. Check `crops/` for every region alert - alerts are where a "static" scene was not static. Use `paths/` to judge whether movement went where it should. Treat the classes (still/low/medium/high) as measured motion, not meaning.

Long videos: the helper analyzes the whole file but kept frames are budgeted. For hour-scale material, run ranges via the platform's trimming first, or raise `--max-frames` and accept more sheets.

## Sheet density (measured, not guessed)

Sheet readability trades against coverage. Measured on real animation QA material:

- 12 tiles (4x3, 384px thumbs): comfortable for detail reading; UI text states and small markers stay legible. Good default.
- 16 tiles (4x4, 384px thumbs): same readability with more coverage per sheet.
- 32 tiles (8x4, 192px thumbs): large UI text and state changes still readable in the Cinema test; scene order and gross differences are clear; small text and tiny markers need follow-up zooms into `frames/`.
- 64 tiles (8x8, 192px thumbs): overview only. Big state changes visible, detail gone. Use for navigation, then zoom.

Default 4x3. Escalate by opening the individual kept frames, not by shrinking tiles further. Raise density only for a first-pass triage of long videos.

## Persistence and hygiene for review material

- Save source videos and run outputs you will need again to durable storage immediately (the project's own storage/repo, not a temp workspace). Scratch workspaces are wiped; re-downloading from chat history is not a backup strategy.
- Keep private project videos out of public repos. This skill's folder must never contain user footage; tests generate their own synthetic clips.
- Reuse the existing project repo before creating a new one.

## Limits

Motion scores are luminance differences at small size: fades, lighting shifts and compression noise also read as motion; very dark motion reads low. aHash dedup compares global appearance - the region-alert lane exists for the small-change case; check alerts before trusting a hold. Segment classes are measured motion, not intent. The tool reduces frames honestly; the reviewer still owns the verdict.

## Tests

`python3 video-review/scripts/test_video_review.py` generates synthetic clips with known holds, moves, cuts, a blinking region and a duplicate hold, then asserts the pipeline finds them. Requires ffmpeg.
