---
name: geometric-design
description: Build and audit source-backed monochrome symbol geometry, proportional compositions, responsive UI token systems, and design grammar with deterministic offline Node tools. Use when geometric correctness, golden-ratio logo paths, φ provenance or reversible vector suggestions matter; not for generic writing or decorating already-accepted designs.
compatibility: Portable Agent Skills; optional Node.js 22+ for bundled offline JavaScript. Free renderer/browser optional for genuine raster/DOM checks; no paid APIs or other skill dependency.
---

# Geometric Design

**Experimental alpha.** Technical-preview scope only. There is no independent blinded evidence of creative superiority; that gate is `NOT_EVALUATED`.

## Workflow and activation

Inspect the request, original artifacts and allowed changes. If a locked design/reference exists, preserve it. Read [canonical geometry policy](references/geometry-policy.md), choose only the relevant specialist mode and preserve untouched input. The bundled CLI requires Node.js 22+ and creates **new output paths** only. For any visual result, actually render/open/inspect it; source mathematics is never proof of recognition, aesthetics or WCAG compliance.

| Mode | Offline command from this skill folder | Boundaries |
| --- | --- | --- |
| Black symbol construction | `node scripts/s2/cli.mjs construct INPUT.json --out NEW.svg --report NEW.json` | Bounded SVG subset, connected black region default; multipart requires explicit mode; white counters paint white rather than alpha transparency |
| Golden-ratio arc paths | `node scripts/golden/arcs.mjs check INPUT.svg --base R --overlay NEW.svg --report NEW.json` | Required for every golden-ratio outline, see the gate below; handles the arc paths the bounded S2/S4 engine rejects |
| Source validation | `node scripts/s2/cli.mjs validate INPUT.svg --report NEW.json` | Non-orthogonal Booleans, free-form path curves, effects and unsupported XML fail closed |
| Standalone audit | `node scripts/s4/cli.mjs audit INPUT.svg --report NEW.json` | Native or supported SVG source; declared relations differ from inferred φ hypotheses; screenshot pixels not vector provenance |
| Non-destructive proposed repair | `node scripts/s4/cli.mjs propose INPUT.json --shape ID --radius VALUE --rule RULE --reason REASON --base-sha SHA256 --out NEW.json --report NEW.json` | Baseline digest required; compare all hard constraints/topology and request approval before identity change |
| Nested composition | `node scripts/s5/cli.mjs compose BRIEF.json --out NEW.json` | Three distinct semantic region families; fixed reference disables arbitrary variation |
| UI tokens | `node scripts/s5/cli.mjs tokens BRIEF.json --out NEW.css --report NEW.json` | φ-derived provenance, bounded accessible overrides and container-query fallbacks |
| HTML preview | `node scripts/s5/cli.mjs preview BRIEF.json --out NEW.html` | Inspect real browser output; no screenshot assertions from generated HTML alone |
| Cross-domain grammar | `node scripts/s6/cli.mjs grammar INPUT.json --out NEW.json` | Explicit rules and unresolved soft deviations; no universal beauty scoring |

Start with [synthetic sample brief](examples/brief.json) or [grammar input](examples/grammar-input.json). Do not assume arbitrary real artwork fits the limited subset. The default spacing model preserves the existing preview CSS and uses the current φ-derived `gap-card` rem token as the *reference-root* composition contract. At a 16px root the gap is ~12.944px; at a 32px root it computes ~25.888px. Proportional region models are not live DOM measurements; inspect actual browser pixels independently.

## Golden arc gate (every golden-ratio path, every time)

Whenever a logo, symbol or outline is meant to follow the golden ratio, calculate it, then prove it. An eyeball pass or a circle drawn on top afterwards is not proof.

1. **Lock one base radius R.** Every arc uses `R / φ^n`, n a whole number (`node scripts/golden/arcs.mjs ladder --base R`). A radius that has no n does not belong in the drawing.
2. **Calculate joins, never drag them.** For an arc between two known circles, run `bridge --base R --step N --a x,y,r --b x,y,r`. It gives the centre and both tangent points. Pick the solution on the correct side; add `--side-a outside` or `--side-b outside` where the new circle sits outside that circle. No solution means another step or a moved circle, not a freehand patch.
3. **Export true `A` arcs and tangent lines** with at least 4 decimals. No Béziers (`C S Q T`), no elliptical arcs, strokes already outlined.
4. **Check the final file:** `node scripts/golden/arcs.mjs check FILE.svg --base R --overlay NEW.svg --report NEW.json`. List intended sharp tips with `--corners "x,y x,y"`; every other join must be tangent within 1°, every radius within 0.5% of its rung.
5. **On FAIL, fix and run it again.** Each `off-ladder` finding names the nearest golden radius. Recalculate the joins after changing a radius. Do not loosen a tolerance or declare a corner to hide a kink.
6. **Open the overlay and the render**, then hand over the SVG with the report: base, steps used, result. `GEOMETRY_OK` proves the construction only. Looks, recognition and small sizes still need eyes and the owner's approval.

Say "golden ratio" about a path only with a `GEOMETRY_OK` report made with a declared `--base`. With no Node runtime, or only a PNG, report the gate as `NOT_EVALUATED`. Deliberate optical corrections off the ladder are allowed only if the owner agrees, and then the mark is described as "golden ratio with optical corrections".

Worked example: a bulge built as R 219.8, 107.1, 219.8 looked pinched. 219.8 / 107.1 = 2.05, which is no rung. `bridge` gave 135.84 (R / φ) with joins at (98.28, 50.93) and (110.90, 152.73), and the check passed.

## Evidence and operating discipline

Separate `SOURCE_CHECKED`, `RENDERED_OBSERVED`, `NOT_EVALUATED`, `INDETERMINATE`, and `UNSUPPORTED`. If no renderer, continue source checks and identify the blocked visual gate. For visual acceptance run actual 8/16/24/32/64/128px captures (logos) or responsive browser checks (UI), inspect pixels and regressions, then fix and recheck. Any optical correction remains a proposed variant until owner approval.

Only offline built-in Node modules are required; optional actual raster checking uses locally available free Inkscape. No credential searches, in-place brand edits, deployment, or hidden paid tools. The `gauntlet-loop` skill is not a runtime requirement and is not modified by this skill.
