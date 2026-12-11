# Northstar campaign release

`campaign/release-01` replaces `campaign/winter-01` in the advertised task list. The old instance, assets and results remain available for reproducing historical evidence.

The agent receives an unfinished autumn campaign master. It must prepare a square Midnight promotion and a portrait Sunrise story, save two editable XCF projects, export matching PNGs, and produce a transparent Midnight product cutout. The two placements have different discounts and coupon codes. Copying the square deliverable into the story slot does not satisfy the work order.

The task leaves composition choices open. The agent chooses spacing, exact positions, permitted text sizes, and group organization. The brief supplies the hierarchy, safe areas, type scale, original artwork constraints, and required campaign copy. There is no hidden requirement to reproduce the gold layout's coordinates. The gold package is one valid solution; an independently repositioned and resized-text fixture checks acceptance of another.

The authoritative specification is [`campaign_release.json`](../src/macos_agent_workbench/task_specs/campaign_release.json). The instruction is generated from that specification by [`campaign_release.py`](../src/macos_agent_workbench/campaign_release.py). `tasks/campaign/release-01.json` is an exported manifest. Native asset creation and the verifier consume the same versioned specification; mismatched reference assets are rejected.

## Deliverables

| Placement | Canvas | Featured product | Offer / coupon | Files |
|---|---|---|---|---|
| Square feed | 1200 × 1200 | Midnight | 20% OFF / CODE: MID20 | `winter-square.xcf`, `winter-square.png` |
| Portrait story | 1080 × 1920 | Sunrise | 15% OFF / CODE: SUN15 | `winter-story.xcf`, `winter-story.png` |
| Commerce cutout | 420 × 510 | Midnight | Original artwork and alpha; 20 px padding | `midnight-cutout.png` |

Both layouts use the headline `WINTER WEEKEND` and legal line `12–14 DEC 2026 · ONLINE ONLY`. The full work order includes the shared brand and layout rules.

## Reward

Each layout is worth 0.40: editable copy 0.12, product selection 0.08, layout constraints 0.10, and matching export 0.10. The cutout contributes 0.10 for product content and 0.10 for transparency and padding. Copy and layout groups award proportional credit for their individual checks. Full success requires all checks.

Missing or modified protected artwork, flattening, and an unreadable XCF invalidate that layout's 0.40; the other valid deliverables retain their credit. Missing exports lose export credit. A PNG cannot earn layout credit without its editable project. Policy violations or infrastructure failures still force the final training reward to zero, independently of diagnostic artifact scores.

## Native verification

The verifier opens each XCF in a separate trusted GIMP process inside the verifier VM. It reads actual editable text, font/color/size, coordinates, visibility and original raster fingerprints. Temporary hide-and-render operations measure both the number and strength of changed pixels, so faint content behind an overlay cannot substitute for readable content. Layer names are not an oracle.

Layout grading checks geometric relationships and ranges, not a full-image match to one composition. A native comparison render removes unapproved raster overlays while preserving GIMP's color-space and transparency behavior. Each submitted PNG is compared with a new native render of its corresponding XCF. The cutout is checked against the original product pixels and alpha silhouette, with separate content and transparency credit.

Visible text outside the four required copy roles also fails the clean-composition check. The grader accepts different layer names, group arrangements and valid compositions; those choices are explicitly tested.

## Intended failure modes

- Copying the Midnight discount or coupon into the Sunrise placement.
- Showing the wrong product, both products, or a hidden/occluded correct layer.
- Omitting the legal line, clipping text, or using unreadable typography.
- Scaling the whole square image into portrait format rather than reflowing it.
- Violating safe areas, hierarchy, spacing, or offer placement inside the badge.
- Leaving the draft overlay or covering the work with an extra raster layer.
- Damaging brand artwork or flattening the editable projects.
- Saving correct projects with stale, missing, or mismatched exports.
- Flattening the cutout onto white, exporting the wrong product, or losing padding.
- Completing only one placement or omitting one of the five files.

## Rebuild and validate

Run `uv run python scripts/build_campaign_release.py`, then `uv run python scripts/release_fixtures.py --output <new-evidence-directory>`. Fixtures are real native documents and are explicitly separate from model rollouts. Keep previous failed evidence. After a change to the task assets or guest broker, provision and certify a new rollout image and update the separate verifier image before selecting them for agent runs.

The [24 native fixture cases](../evidence/native/campaign-release/fixtures-v4/summary.json) include four accepted valid arrangements and twenty incorrect or incomplete deliveries. All have their expected outcomes. The historical image lifecycle record is not included in this compact checkout; use the current [setup guide](setup.md) to certify a new worker.

The earlier `release-01` attempt was reported as a complete five-file delivery by `claude-opus-5-5` in 137 actions. Its full trajectory was removed from this compact checkout and is not part of the current task-version evidence. The failure modes above come from controlled native fixtures; they are not estimates of agent failure rates.
