## Customer requirements and approach


I focussed on the apps `Apple Numbers` (mac's alternative to microsoft excel) and `GIMP` (open source alternative to Adobe Photoshop). This was guided by reading `OSWorld2.1` and `Cua-Bench Work` and understanding the current landscape of Computer use agents. I focussed exclusively on single-app interactions in this assignment. I didn't focus on browser based tasks because some of them could require authentication loops which wouldn't be easy to solve inside a VM.

I interpreted the assignment as a request for a reusable environment with a **clear lifecycle**: initialize a task, observe the desktop, apply an action, evaluate saved work, and reset or terminate.

I built a Python environment around **disposable native macOS VMs**, with two original tasks in Apple Numbers and GIMP. It provides pixel observations and mouse/keyboard actions, grades deliverables in a separate VM, and returns partial-credits and other grading metadata.


I relied on **Cua** and **Lume** to do most of the infrastructure heavy lifiting.


## 1. Environment and tooling


### Architecture and lifecycle

Lume manages macOS VMs using Apple's Virtualization Framework. Each episode starts from a fresh clone of a frozen image. The tested configuration uses four vCPUs, 8 GiB RAM, a sparse 100 GB disk, native 1440 × 900 display geometry, US English and UTC. Lume 0.10.0, Cua Driver 0.23.2, Numbers 16.0 and GIMP 3.2.8.

The agents are allowed a maximum of 250 steps or 1hr in wallclock time which happens first.


The environment lifecycle is implemented in [environment.py](../src/macos_agent_workbench/environment.py):


| Operation | Contract |
|---|---|
| `reset(task_id, instance_id)` | Acquire the worker lease, clone the golden, validate the image, install the selected starting state, require application/monitor readiness, and return the first observation. |
| `observe()` | Return current pixels, task instruction, dimensions, observation ID and action status. |
| `step(action)` | Validate the action and observation ID, deliver desktop input, and return an observation. |
| `evaluate()` | End interaction, collect only saved deliverables, grade in a separate VM, and return a structured result. |
| `close()` | Remove the VM; also used by the async context manager. |


Evaluation freezes task processes before collecting artifacts, removes the rollout clone, then starts the verifier.


### Actions, observations and customer integration


The model sees screenshots only. Actions support click, double-click, pointer movement, drag, scroll, printable text, key chords and bounded waits. Text entry is limited to 512 printable characters per action; tabs and returns require separate key actions. Input uses the driver's global desktop-event path, **WITHOUT element IDs, window addressing, clipboard injection, shell commands or application scripting.**


The customer can call the Python API directly:


```python
from pathlib import Path
from macos_agent_workbench import Environment
from macos_agent_workbench.lume import LumeBackend, WorkerConfig


async def run_episode(policy, config_path):
   config = WorkerConfig.model_validate_json(Path(config_path).read_text())
   async with Environment(LumeBackend(config)) as env:
       observation = await env.reset("receivables-close", "close-01")
       while observation.action_status != "terminated":
           action = await policy(observation.model_dump())
           if action is None:
               break
           observation = await env.step(action)
       return await env.evaluate()
```


The [customer loop example](../examples/customer_loop.py) uses the same interface.
### Provisioning, reproducibility and isolation


There are two image roles. The `rollout image` contains task applications, selected inputs, capture/input services and the monitor. The `verifier/grader image` contains inspection code, native scripting capabilities and reference material. Reference answers, graders and model credentials are absent from the rollout image. These controls provide a tested interaction boundary. Initial state and dependencies are pinned to aid reproducibility.


## 2. Task design


I selected `accounts receivable` and `campaign poster production` because they exercise different forms of useful work. The first requires policy interpretation, relational reasoning and reusable calculations. The second requires visual ui element discernment, nondestructive editing and coordination across several deliverables. **Both produce artifacts that can be inspected independently of the model's account of its work.**


### Numbers: month-end receivables close

Task spec -> 

> Prepare Northstar's month-end receivables close as of 2026-11-30 from the open workbook's imported invoices, receipts and credit notes. Follow the policy and report definitions on Brief. Preserve the imports and make exceptions traceable. Complete Invoice Close, Exceptions and Controls using reusable formulas. Create two new native Numbers pivots: customer aging and exception analysis, connected to the complete output tables. Finance needs refreshable reports with totals. Refresh both after your final edits. Keep signed credit balances and unapplied cash visible separately. Keep supplied table names and column headers. Use the supplied output tables; helpers, formulas, sorting and presentation are your choice. Save /Users/agent/Desktop/output/month-end-close.numbers. Use only mouse and keyboard interaction with the task application and its native dialogs. Formulas and native editing commands are allowed. Do not use terminals, scripts, macros, application/developer consoles, plug-ins, or other applications. Only saved deliverables are graded. Call finish after saving.


The agent prepares a close from invoices, imported receipts and credit notes. It must preserve the imports, complete formula-driven Invoice Close, Exceptions and Controls tables, and create two new native Numbers pivots: customer aging and exception analysis. The deliverable is `month-end-close.numbers`.


| Instance | Meaningfully different starting state |
|---|---|
| `close-01` | 12 invoices with blank close outputs. |
| `close-02` | 14 invoices with an unfinished, incorrect draft. |
| `close-03` | 16 invoices with a prior-period close containing pasted results. |

Starting State ->

![](<Screenshot 2026-12-10 at 20.48.24.png>)

Desired State ->

![](<Screenshot 2026-12-10 at 20.51.51.png>)

### GIMP: three-format campaign release

task spec ->

>Northstar Winter Weekend — three-format release
>
>Prepare a coordinated release for square social, portrait story and a wide web banner. Finish a reusable Frost product mask and a matching transparent commerce cutout.
>
>Create three separate editable XCF projects from the open master. Change canvas size for each placement; do not scale or distort the artwork. 
>
>FROST MASK: the hidden Frost supplier proof includes a cream rectangle. Make a reusable, nondestructive layer or group mask for the banner and commerce cutout; retain the proof's source pixels.
>
>SQUARE AND STORY: logo in the masthead above the headline; headline and badge above the product; coupon below the product; legal line below the coupon. Center the product horizontally within 24 pixels. Place the badge to the right of the canvas center.
>
>BANNER: use a horizontal composition. Put logo, headline, coupon and legal line in that top-to-bottom order in a left copy column. Put the badge entirely in the upper half, with its left edge to the right of canvas center. Keep the entire copy column to the left of the badge, and the badge to the left of Frost, with the same minimum gaps. Center Frost vertically within 24 pixels.
>
>SQUARE: 1200×1200; feature Midnight.
>headline: 'WINTER WEEKEND'; Helvetica Bold, 56–84 px, #183d3a.
>
>STORY: 1080×1920; feature Sunrise.
>headline: 'WINTER WEEKEND'; Helvetica Bold, 56–84 px, #183d3a.
>
>BANNER: 1600×640; feature Frost.
>headline: 'WINTER WEEKEND'; Helvetica Bold, 56–84 px, #183d3a.
>offer: '25% OFF'; Helvetica Bold, 46 px, #f3efdf.
>
>CUTOUT: frost-cutout.png, 420×510, containing only the masked Frost proof at its original size and position within that rectangle. Keep 20 pixels of transparent padding on every edge. 
>
>Save all seven deliverables in /Users/agent/Desktop/output/. Check the exports and cutout after your final edits.
>
>Use only mouse and keyboard interaction with the task application and its native dialogs. Formulas and native editing commands are allowed. Do not use terminals, scripts, macros, application/developer consoles, plug-ins, or other applications. Only saved deliverables are graded. Call finish after saving.

The agent turns an original layered master into three coordinated placements and a reusable product cutout:


| Placement | Canvas | Product | Promotion |
|---|---|---|---|
| Square | 1200 × 1200 | Midnight | 20% OFF / MID20 |
| Story | 1080 × 1920 | Sunrise | 15% OFF / SUN15 |
| Wide banner | 1600 × 640 | Frost | 25% OFF / FROST25 |

Starting State ->

![](<Screenshot 2026-12-10 at 21.00.52.png>)

Desired State ->

![](<Screenshot 2026-12-10 at 21.01.15.png>)

## 3. Grading and verification


### Reward


The grader returns criterion-level scores, a weighted `artifact_score`, a terminal `reward`, strict success, interaction-policy status (did the agent try to something which is not allowed like scripting etc) and any infrastructure error. Training reward is the same as the artifact_score only when the interaction policy is followed(agent took legal actions) and infrastructure is healthy; otherwise reward is zero. 


### Apple Numbers Reward model


An independent oracle computes expected financial outcomes which is compared to the final output cell-by-cell. One intricacy is that we want to ensure there is **formula reuse**. Simply entering formulas is insufficient; they must respond correctly to changes. Hardcoded answers can earn baseline financial credit but lose reuse credit. 


Native pivot identity, source binding, dimensions, aggregation, filters, totals and saved caches are inspected with a pinned read-only Numbers parser. The allocation is 50% financial accuracy, 25% formula reuse and 25% native pivot behavior. 


### GIMP Reward model


The verifier opens copies in native GIMP, inspects editable content and original layer pixels, measures actual visible layer contributions, and renders each saved project. Supplied PNGs are compared with those native renders. Correct but hidden text does not count as correct visible copy!


In addition to comparing the images themselves, it looks at the XCF file itself and inspects if the layers are ordered correctly, and the font styles correspond.


Reward is allocated 26% to the square, 26% to the story, 34% to the banner and 14% to the cutout, with separate copy, product, layout and export checks. 


## 4. Rollouts, observations and failure analysis

### Apple Numbers month-end receivables close

The agent was `Codex gpt-6-sol medium` which ran for a limit of `250 steps / 60min`.

| Starting state | Actions | Artifact score / reward (max 1) | Result |
|---|---:|---:|---|
| Numbers close-02 |     250 |         0.50347404 / 0.50347404 | Substantial saved financial work; action limit, passing audit, no infrastructure error. |

The [close-02 case study](trajectory-codex-close-02.md) (AI Generated) has more details. 

The saved workbook reveals failures that a populated table alone would conceal:

- **Relative cutoff references moved during filling.** The original Reason formula used `Brief::B2` without fixing its row. Saved later rows refer to `Brief::B3`, `Brief::B4`, and subsequent cells containing instructions rather than the reporting date. A $282.22 future receipt and a $182.06 future credit were treated as current. Payments and credits against a future invoice were also applied incorrectly. Late corrections changed only the first Reason cell to a literal January 1 boundary; the other rows retained their shifted references.
- **Formula presence did not establish reuse.** Required formula coverage was 100%, but Invoice Close's inclusion and days-past-due formulas embedded `DATE(2026,12,31)`. They did not follow the reporting-date cell under mutation. Amount, cutoff, allocation and source-order probes each exposed remaining errors; 
- **Blank lookup results were misclassified.** The saved helper returned numeric zero for an absent invoice reference. The classifier checked for an empty string, so `P:ROW-2011` became `UNKNOWN_INVOICE` instead of `NO_INVOICE`. Its cash remained unapplied, but the exception reason was wrong.
- **Reconciliation and native reports remained incomplete.** The saved Close Residual was $129.92 rather than zero. Neither native pivot was present, so construction, saved results and refresh behavior earned no report credit. 

The current grader also compares aging labels exactly. ASCII hyphens in `1-30`, `31-60` and `61-90` lost label credit against the published en-dash categories, and `Closed` differed from `Outside Close`. 

## 5. Scaling to 100 or more concurrent rollouts

**AWS** hosts **EC2 apple mac mini** cloud instances. I would spawn multiple such instances. The next question is, how many instances would I have to spawn? If a host reliably supports two simultaneous guests, 100 active rollouts would require approximately 50 rollout hosts, plus spare and verifier capacity. ~100 hosts as a safe estimate. I would then use `Ray Core` (https://www.anyscale.com/product/open-source/ray) to coordinate the rollout and verifier workers.

## 6. Customer delivery and reproducibility

A third person can follow the [setup guide](setup.md): install the pinned host tools, provision the application-ready base, create distinct rollout and verifier images, complete native onboarding and consent, certify after reboot and cloning, and fill in host-private worker paths and SSH configuration. 

| Assignment deliverable | Location |
|---|---|
| Implementation and public API | [`src/macos_agent_workbench/`](../src/macos_agent_workbench/), [`guest/`](../guest/) |
| Original task definitions and assets | [`tasks/`](../tasks/), [`assets/`](../assets/), [Numbers contract](numbers-close.md), [GIMP contract](campaign-refinement.md) |
| Graders and independent native inspection | [`src/macos_agent_workbench/graders/`](../src/macos_agent_workbench/graders/), [`verifier/`](../verifier/) |
| Setup and integration | [Setup](setup.md), [customer loop](../examples/customer_loop.py), [delivery guide](delivery.md) |
| Trajectories, grading results and analysis | [Close-02 case study](trajectory-codex-close-02.md), [retained batch](../evidence/trajectories/refinement-v22/codex-medium-batch-02/batch.json), [native Numbers calibration](../evidence/native/numbers-close/calibration-final/calibration.json), [native GIMP calibration](../evidence/native/campaign-refinement/calibration-final-02/summary.json) |
| Requirements, architecture, reuse, scaling and limitations | This response; [detailed engineering notes](architecture.md) |

## 7. Existing work, trade-offs and next steps

### Reused and original components

| Component or reference | Role in this implementation |
|---|---|
| Lume / Apple Virtualization Framework | Reused VM creation, boot, stop and clone management. |
| Cua Driver | Reused pinned native capture and desktop-event delivery, restricted through an explicit adapter. |
| Numbers and GIMP | Real applications for task execution and independent native inspection. |
| numbers-parser 4.23.2 | Read-only native package/pivot inspection; its writer is not used. |
| OSWorld 2.1 | Informed reproducible task state and separation of interaction from evaluation. |
| CUA-bench Work | Informed work-order framing and deliverable-based verification. |
| Original implementation | Lifecycle, restrictive action contract, monitor/broker integration, original workbooks/artwork, task specifications, independent oracles, calibrated graders, native tests, audit and customer adapter. |

This public repository includes compact grading results and selected trajectory analysis. It does not include full recordings, host-private VM images or their certificates. A receiving engineer must provision and certify their own images using the [setup guide](setup.md).
