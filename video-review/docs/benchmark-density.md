# Sheet-density benchmark (seeded defects, blind review)

Exploratory measurement of how tiles-per-image affects visual defect
detection on contact sheets. Not a controlled study; read the confounds
before quoting any number.

## Method

- Stimulus: synthetic 40 s "demo app" recording (640x360, 10 fps) with normal
  motion (moving card, header, button, status text). Generator:
  `scripts/benchmark_seed.py`.
- 5 seeded defects spanning salience tiers, each visible in exactly one of
  the 64 evaluation frames: full-width red banner (t=4.06), button disappears
  (t=11.56), whole-frame color inversion (t=19.06), small red status-text
  change (t=29.06), small red corner dot (t=36.56).
- All four conditions show the SAME 64 frames; only packing varies:
  8/img (480px tiles, 8 pages), 16/img (480px, 4 pages), 32/img (240px,
  2 pages), 64/img (240px, one image). Same renderer as the skill's sheets.
- One blind reviewer per condition, neutral prompt ("list any deviations
  with tile/timestamp"), ground truth withheld until all finished.

## Results (detections / false positives)

| condition | found | missed | FP | notes |
|-----------|-------|--------|----|-------|
| 8/img 480px | 5/5 | - | 0 | second pass with crops after initially skipping tiles |
| 16/img 480px | 4/5 | button | 0 | dot mislocalized by one tile (inside grid error) |
| 32/img 240px | 4/5 | button | 0 | same miss + mislocalization; reviewer flagged size limit |
| 64/img 240px | 5/5 | - | 0 | NOT comparable: reviewer used 4-6x zoom and pixel-analysis scripts |

## Confounds (read before interpreting)

One reviewer per condition, so reviewer variance is uncontrolled; condition A
needed a second pass; condition D used tooling no sheet-only reviewer has;
single synthetic stimulus; single trial. Detection here is NOT monotonic in
density: two conditions missed the same medium-salience defect that a
larger-tile re-read and a tooled review caught.

## What is defensible

- At 240px tiles, an unaided single-pass reader can miss a medium-salience
  element disappearance; 480px tiles plus a second pass caught all five.
- For defect hunting, prefer fewer tiles per image (<=16) or expect to zoom.
- Temporal coverage is a separate question: adaptive sampling (this skill)
  kept all 5 defect frames in 23 kept frames including a 0.1 s flash, while
  even-spaced grids missed defects at every density tested. Sampling misses
  are not a visual-capability result.
