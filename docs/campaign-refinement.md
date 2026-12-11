# Three-format campaign release

`campaign/release-02` adds a wide banner and a reusable product mask to the earlier square-and-story task. The original successful `release-01` trajectory and its specification remain available. The harder version asks for seven saved files: three editable XCF projects, their three matching PNG exports, and a transparent Frost cutout.

| Placement | Canvas | Product | Offer / code | Legal dates |
|---|---|---|---|---|
| Square | 1200 × 1200 | Midnight | 20% OFF / MID20 | 12–14 DEC 2026 |
| Story | 1080 × 1920 | Sunrise | 15% OFF / SUN15 | 12–14 DEC 2026 |
| Banner | 1600 × 640 | Frost | 25% OFF / FROST25 | 13–14 DEC 2026 |

The master supplies original artwork and editable text. Frost arrives as an opaque supplier proof with a cream field, a light label, and a faint shadow. The agent must retain its source pixels and use a layer or group mask. Removing every cream-colored pixel would also damage the label; retaining every pale pixel leaves a matte or halo. Flattening a visually convincing cutout loses the editable-source requirement.

The work order leaves exact positions, spacing, type sizes within stated ranges, layer names, grouping and editing method open. It publishes the hierarchy, minimum gaps, margins, required copy, source preservation, mask behavior and export requirements. There is no hidden requirement to reproduce the reference composition. The banner requires a horizontal composition; resizing the story canvas alone is insufficient.

## Independent verification

The verifier opens copies in native GIMP, inspects editable text and original layer pixels, renders each saved project, and compares each supplied PNG with that render. Native layer contributions establish that required content actually appears. A hidden correct text layer does not establish visible copy correctness.

For Frost, the verifier isolates the actual masked product from the saved banner while retaining parent masks and opacity. It checks removal of the background, preservation of opaque product detail, silhouette overlap and the semitransparent shadow. Small antialiased edge changes are accepted. It then compares the submitted commerce PNG with that native isolated render. These checks distinguish a good mask from a damaged light label, an opaque shadow, a cream halo, and a stale cutout.

Whole-image SSIM is not the primary pass criterion: a large cream background can dominate a similarity score despite incorrect copy or product details. Mask checks use local alpha measurements, and export consistency compares the saved native rendering. Structural and semantic requirements are scored separately.

Square and story each carry 26% of the reward, the banner 34%, and the matching cutout 14%. Each project's copy, product, layout and export groups retain separate partial credit. A corrupt or destructively altered project loses that project's credit; other valid deliverables retain theirs. Every group plus the interaction audit must pass for strict success. Full definitions are in [the versioned specification](../src/macos_agent_workbench/task_specs/campaign_refinement.json).

## Failure modes to distinguish

- Carrying square promotion copy or legal dates into the banner.
- Producing three files without adapting the horizontal composition.
- Erasing the light label while removing the surrounding cream field.
- Leaving a matte, halo, clipped shadow or opaque shadow.
- Applying the mask destructively or losing original hidden product layers.
- Exporting before the final edit, or saving a cutout from an earlier mask.
- Finishing the artwork but missing a native project or export at the action limit.

Native calibration accepts the gold, alternative layout, renamed layers, reorganized layers, a group mask and softened masks at 0.5 and 1 pixel. Intentionally incorrect fixtures and genuine agent attempts are recorded separately. Native fixture mutations are trusted test setup, not examples of permitted agent actions.

An additional 1-pixel native blur exposed an overstrict boundary check. The corrected grader measures opacity in the product interior and tolerates negligible alpha tails (up to 4/255) beyond the antialias band. The original false rejection is retained; the corrected native case and rechecking all 27 retained native cases pass. Halos, matte rectangles and lost light labels still fail.

A separate opaque-mark fixture confirms that all 20 padding pixels remain fully transparent. Small-difference tolerance in export comparisons cannot bypass this explicit padding rule.
