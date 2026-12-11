# Setup and native validation

Run on an Apple Silicon Mac with enough free disk space for a 100 GB sparse guest, its immutable images, recordings, and the restore download. The prototype uses one 8 GiB guest at a time. All paths in the worker JSON must be absolute.

## Host dependencies and tests

```sh
uv sync --frozen --all-extras
uv run pytest -q
uv run ruff check src scripts guest verifier tests examples
uv run macos-agent-workbench doctor
uv run python scripts/install_lume.py
uv run python scripts/verify_driver_source.py
```

Install `ffmpeg` for lossless episode videos and the Xcode command-line tools for `swiftc`. The exact Python resolution is included in `uv.lock`. `scripts/install_lume.py` checks the official 0.10.0 archive SHA-256 and installs locally under `.local/bin`; it does not replace a system Lume installation. Set `LUME_TELEMETRY_ENABLED=false` for the commands below.

## Create the base guest

```sh
LUME_TELEMETRY_ENABLED=false .local/bin/lume create macos_agent_workbench-base \
  --cpu 4 --memory 8GB --disk-size 100GB --display 1440x900 \
  --ipsw /absolute/path/to/pinned-restore.ipsw --unattended tahoe \
  --storage "$PWD/.local/vms"
uv run python scripts/provision_host.py
```

For the first feasibility run, `--ipsw latest` was resolved to an exact Apple restore build and recorded in the evidence manifest. Reproduction must use that recorded build and its checksum, not an unrecorded future `latest` image. The base creator uses Lume's factory `lume` management account during trusted provisioning only. Replace its password access with a private host SSH key before sealing either image.

`provision_host.py` copies **existing** host Numbers, GIMP, and pinned Cua Driver application bundles into the disposable guest; it does not modify the host applications. It installs a portable Python interpreter, original initial assets, the broker, the compiled guard, and the event-test app. The private build/cache directories are ignored by Git. The original GIMP source vectors and native task inputs are already included in `assets/`.

The GUI account is a separate nonadministrator named `agent`. Run `provision/guest_setup.sh` **inside the disposable guest** as root, with a temporary password supplied in `AGENT_WORKBENCH_AGENT_PASSWORD`. The script requires `/var/tmp/AGENT_WORKBENCH_DISPOSABLE_VM` to prevent accidental execution on the personal host. Configure autologin for this account in the guest. Pin US English, GMT (the fixed UTC offset accepted by macOS), light appearance, 1440×900, and the included Helvetica fonts. `hm-display --set` selects native 1440×900 at scale 1.0; the broker repeats this trusted setup after cloning because the new virtual display identity can restore Retina scaling. Confirm that every application opens without onboarding dialogs.

If a copied Numbers bundle requests App Store authorization, complete its installation interactively in the base VM. This setup step may need the operator's account; **task execution must not require authentication**. Sign out of any services after installation and ensure the task user has no cloud documents or personal credentials. Do not embed host account tokens in a golden image.

## Two images with separate capabilities

Create the verifier from the application-ready base **before** removing GIMP scripting. Install the Python package and dependencies into its `/Library/AgentWorkbench/venv`. Create `/Library/AgentWorkbenchVerifier/VERIFIER_IMAGE`, then run `uv run python scripts/provision_verifier.py --ip GUEST_IP` from the host. This installs the inspector, locked native dependencies, and campaign references only when the verifier marker exists and the rollout marker is absent. Host and guest Python versions must match. The `saved/` and `work/` directories must be absent in the stopped golden. The verifier account needs its own Numbers Automation consent and CuaDriver Accessibility/Screen Recording grants, provisioned through the signed app and verified by real capture. The rollout monitor is not installed in the verifier. Close all provisioning documents normally, quit Numbers, and clear its container saved application state before sealing; killing the process alone can restore old windows. For the tested Numbers build, the state directory is `/Users/agent/Library/Containers/com.apple.Numbers/Data/Library/Saved Application State`. Run `uv run python scripts/seal_image.py --config .local/worker.json --vm macos_agent_workbench-verifier --role verifier` after clearing test files. This flushes writes and requests an actual guest shutdown before the image is cloned.

In both image roles, open **System Settings → Notifications → Tips** and turn **Allow notifications** off, then reboot before sealing. The pinned macOS 27 build stores the Tips notification flag in the `group.com.apple.usernoted` preferences. Native certification and rollout preflight read this setting; missing, enabled or unknown state fails reset noninteractively. Verify the native toggle after reboot and cloning. Disabling the protected Tips launch agent did not persist in the tested cold clone and is not used as a readiness condition; keep SIP enabled. The stored notification setting prevents the observed persistent “What’s new” banner from covering task controls. It is not a claim that every possible macOS system alert is suppressed.

On the rollout image, run guest setup with `rollout`. It removes GIMP Python/Script-Fu/console plug-ins, locks configuration ancestors, protects application bundles, hides other instance inputs from the task user, and disables launch shortcuts. Its initial tasks reside under root-only `/Library/AgentWorkbench/tasks`; only the requested instance is copied to the task desktop at reset. Never install verifier code, reference renders, gold projects, mutation-probe definitions, or model credentials in this image.

In the rollout guest, run the pinned CuaDriver `permissions grant` command as the GUI user. It launches the app through LaunchServices and verifies its own Accessibility, Screen Recording, and direct-capture permission. The root-owned AgentWorkbenchMonitor app is built by `scripts/build_monitor.py` and started by `/Library/LaunchDaemons/ai.macosagentworkbench.monitor.plist`, independently of SSH. During provisioning only, create `/Library/AgentWorkbench/PROVISIONING_CONSENT` and restart this service; grant **AgentWorkbenchMonitor** its own Screen Recording and Input Monitoring access in guest System Settings. Restart the service after granting access. Remove the provisioning marker before certification and sealing. Its signature and binary are immutable within a golden image; rebuilding requires provisioning and certification again. When replacing a prior monitor build, the old consent records can still refer to its prior signature even when System Settings displays enabled switches. In the disposable provisioning VM only, clear this app’s records with `sudo tccutil reset ScreenCapture ai.macosagentworkbench.monitor` and `sudo tccutil reset ListenEvent ai.macosagentworkbench.monitor`, then request and grant the rebuilt app’s permissions through the provisioning marker and guest System Settings. Restart the service, remove the marker, and verify real capture and events. These commands never belong in episode reset.

Do not grant capture or input monitoring to SSH for rollout operation. Reset never requests or clicks consent. Open real writable Numbers and GIMP task files during provisioning. Exercise Numbers creation and editing in both images. On a disposable local workbook, select a cell and choose **Insert → Comment**; this reliably triggered the Contacts request in the tested Numbers build. Choose **Don’t Allow** and verify Numbers is listed disabled in System Settings → Privacy & Security → Contacts. Discard the empty local comment and remove the onboarding workbook. Do not select a recipient, post a shared comment or share the document. A normal workbook open can pass without triggering this request and still encounter it on a later cold launch. Require the explicit stored decision and repeat the native workflow after reboot and from a fresh clone. Allow GIMP's Desktop access and complete all app onboarding. Disable login app restoration, quit the task apps before sealing, and clear saved application state; otherwise a previous task application can reappear in a new clone. The verifier separately needs Numbers Automation consent. Its inherited rollout driver login job is disabled during verifier provisioning. Native pivot inspection starts the signed driver through LaunchServices with its own verifier capability manifest; it also unloads the inherited job before startup to prevent a delayed cold-login launch from taking the socket. No consent is requested during verification. The verifier also pins native 1440×900 geometry before app launch. Before each pivot refresh, it activates the selected document and waits for its exact document window to remain stably visible; the driver then applies its own strict key-window and foreground checks. Verify actual screenshots, visible window titles, and keyboard/mouse events after a reboot and from fresh clones; a status flag alone is insufficient. Missing consent is an infrastructure failure requiring image provisioning. Confirm the driver daemon has a private Unix socket and no exposed TCP listener.

The supplied PF configuration blocks guest-originated external traffic and allows only loopback, DHCP, and SSH from the Lume host gateway. Verify the actual gateway before applying it. Apply guest firewall policy before certification, flush any prior nonmanagement network state, and test both IPv4 and IPv6 egress. The host's network and model access remain available. No host folder shares or clipboard devices may be attached to a rollout.

## Certification and image sealing

Run `scripts/certify_native.py` as root inside a disposable certification clone of the hardened rollout image. The script runs the native event probe, requires actual key/mouse events and changed controls, tests a prohibited Terminal launch, verifies plug-in removal and user write denial, verifies evaluator absence, and tests blocked external access. It only writes a passing certificate if its checks succeed. Keep its detailed result on the host and install the same certificate, root-owned, at `/Library/AgentWorkbench/certification.json` in the golden.

The certificate is scoped to the implemented checks. It pins the signed monitor app, its LaunchDaemon and control client, display helper, broker, firewall, driver capability manifest, application executables, the protected GIMP PNG exporter, Helvetica font, and protected GIMP configuration. The private driver manifest includes the read-only `check_permissions` tool for own-identity preflight; the model still receives only `observe`, `step`, and `finish`. The implemented certificate also checks Script Editor launch, application crashes, event-monitor termination, and direct-IP IPv4/IPv6 egress attempts. IPv6 had no external route in the demonstrated guest; the PF rules block both address families. Native dialog behavior is exercised during task runs; this is not an exhaustive certification of every macOS scripting surface. Unit tests already exercise schema rejection, semantic-route rejection, stale IDs, monitor failure, limits, reset behavior, and policy-gated reward; they do not substitute for these guest tests.

Remove the probe app, its logs, staging archives, bootstrap secrets, personal setup history, and any open documents from the golden. Leave the output directory empty and remove `/Users/agent/Desktop/input/`. Use `scripts/seal_image.py --config .local/worker.json --vm CANDIDATE --role rollout` to verify cleanliness, flush writes, and shut down the guest, then clone/name it `macos_agent_workbench-golden`. An immediate host-process stop after removing files is insufficient: real testing reproduced stale fixture directories after such a stop. Test a fresh clone, never mutate the stopped golden during a rollout. Both goldens must have a known SSH host public key recorded in the host's dedicated `known_hosts` file. The backend uses strict host-key checking and never accepts an unknown key during interaction.

Copy `provision/worker.example.json` to a host-private configuration and replace all absolute paths. The broker validates the certificate hash and the recorded root-owned file hashes before interaction. A missing or mismatched certificate stops `reset()`. Trusted preflight reads the monitor service until the named task document has a stable visible window, then promotes that service to enforce the interaction boundary. After initial capture readiness, reset rebinds the signed service through launchd to the logged-in GUI session before creating its episode generation. During trusted startup it waits for fresh window samples; admission and interaction retain strict heartbeat checks. Restarts after promotion and stale generations fail closed. The selected input copy belongs to the task user so it can be edited; the initial asset remains root-only. Before the broker starts, host reset clears restored task/driver processes and a restored provisioning System Settings window in the new disposable clone and explicitly requests the signed driver through LaunchServices after GUI login. `scripts/native_driver_start.py` verifies startup with the login launcher disabled and the driver initially absent.

`scripts/native_export_case.py` runs inside a disposable certification guest after a passing certificate is installed. It uses the production preflight and desktop event path to export a real 1200×1200 PNG, then verifies that a prohibited Terminal launch stops an active PNG exporter. The monitor allows only the pinned PNG executable with the task UID and live GIMP parent; other plug-ins and unbundled processes are not implicitly admitted.

Repeat native certification after a full guest reboot and in a fresh clone before accepting a new golden image. The EventProbe must still be installed for those provisioning checks; remove it before final sealing. `scripts/native_missing_consent.py --config .local/worker.json --artifacts episodes/missing-consent-test` tests the negative path by revoking only a fresh clone's monitor grant, then verifies that reset fails noninteractively as infrastructure error and destroys that clone. `scripts/native_lifecycle.py` covers real dirty resets, cross-instance isolation, policy-gated grading, action limits, and cleanup. `scripts/native_notification_readiness.py --config .local/worker.json --artifacts episodes/notification-readiness` fault-injects an enabled Tips preferences record in one disposable clone, checks rejection before actions, then verifies a configured fresh reset, absence of restored Settings, empty-delivery grading and cleanup. This is a trusted readiness test, not an agent attempt or a notification-delivery test.

## Run the API, Claude Code or Codex

See `examples/customer_loop.py` for the async policy loop. Lifecycle calls belong to the customer harness; the model receives only the observation and action schema.

For the complete serial batch, run `uv run python scripts/collect_rollouts.py --config .local/worker.json --artifacts episodes/batch-1` with a new directory. It retains task and policy failures, creates analysis reports, and stops for investigation after a setup or infrastructure failure. Individual attempts can also be launched as follows.

```sh
uv run macos-agent-workbench rollout --config .local/worker.json \
  --task receivables-close --instance close-01 --artifacts episodes/close-01-attempt-1
uv run macos-agent-workbench rollout --config .local/worker.json \
  --task receivables-close --instance close-02 --artifacts episodes/close-02-attempt-1
uv run macos-agent-workbench rollout --config .local/worker.json \
  --task receivables-close --instance close-03 --artifacts episodes/close-03-attempt-1
uv run macos-agent-workbench rollout --config .local/worker.json \
  --task campaign --instance release-02 --artifacts episodes/release-02-attempt-1
```

The launcher uses the host's signed-in Claude Code with `--restricted`, empty built-in tools and settings sources, explicit settings disabling hooks/plugins/memory, disabled slash commands and Chrome, and `--strict-mcp-config`. It suppresses ambient CLAUDE.md and automatic memory. `--bare` disables the signed-in OAuth/keychain path; `--safe-mode` also suppresses the explicitly configured MCP server in the tested client, so neither flag is used. The retained connection probes demonstrate this distinction.

The MCP server advertises its three tools before starting the VM. A private host gate blocks tool execution until the supervisor validates Claude's initialization inventory against exactly `mcp__episode__observe`, `mcp__episode__step`, and `mcp__episode__finish`. The supervisor inspects streamed tool calls and hook events, revokes the gate on a mismatch, and terminates the client. Environment guard checks also require the gate throughout interaction. Missing initialization or unexpected tools/hooks invalidate the transcript.

The supervisor owns the actual MCP process; the client owns only a stdio relay connected through a private Unix socket. On client exit, the supervisor requests terminal evaluation, retains its response, and closes the adapter. A second `finish` returns the cached result. If cleanup was interrupted, the supervisor acquires the worker lease before deleting only VMs named for episodes created in that attempt's artifact directory. Use a fresh artifact directory for each attempt; existing transcripts are never overwritten.

Pass `--model claude-sonnet-5-5 --effort medium` to select the tested Sonnet configuration. The launcher records the requested settings and rejects a different model in Claude's initialization inventory. Claude's stream identifies the model but does not echo a resolved effort value; the retained command records the explicit `--effort medium` setting.

Codex uses its native app-server protocol and dynamic tools, directly connected to the Python environment. It does not use MCP for episode interaction. The experimental adapter is pinned to `codex-cli 0.175.0` and requires explicit model and effort settings:

```sh
uv run macos-agent-workbench rollout --config .local/worker.json \
  --client codex --model gpt-6-sol --effort medium \
  --task receivables-close --instance close-01 --artifacts episodes/codex-close-01
uv run python scripts/collect_rollouts.py --config .local/worker.json \
  --plan examples/codex-medium-rollouts.json --artifacts episodes/codex-medium-1
```

The current supplied plan assigns all three Numbers starts and GIMP to Codex gpt-6-sol medium. The earlier mixed-model example is retained for reference. A custom nonempty plan may select a subset of distinct task/starting-state pairs, so an infrastructure retry does not require replaying unrelated completed attempts. Each client uses the same instruction, three operations, action schema and 250-action/60-minute limits. Every attempt retains requested configuration and admission evidence. Codex records its resolved model and effort and disables provider fallback.

Codex runs from an empty temporary directory with no host environment attached, no network sandbox access, and scoped settings disabling native code/shell/file/browser tools, plugins, hooks, skills and memory. Its model-catalog override changes only tool registration metadata; model identity, reasoning levels and context limits remain intact. Inherited MCP entries are explicitly disabled by name: an empty configuration table would merge with them. The launcher checks the thread's runtime MCP inventory before sending the work order and rejects enabled servers, unexpected tool requests or native tool items. Dynamic arguments pass through the same JSON Schema validation used by the MCP SDK before any reset or action; malformed arguments return a recoverable tool error without delivering input. The host owns the environment and evaluates saved work on client completion, timeout or error. The client's signed-in authentication remains on the host.

The tested Codex provider allows at most 50 images in a request, which is reached before the model's token context fills. The launcher uses native automatic compaction at 40,000 tokens with image-aware compaction retention. A [110-image probe](../evidence/integration/codex-image-history-probe-01/summary.json) passed through four completed compactions at the actual 1440×900 observation geometry. Model identity, medium effort and task/action budgets are unchanged; this explicit context-management setting is recorded with each attempt. All original observations remain in the host's evidence even after the client compacts its model-visible history.

Transport probes under `evidence/integration/codex-*probe*/` include the original inherited-tool finding and the corrected image/action round trip. These probes have no task VM and are not genuine task attempts. Upgrade the pinned Codex client only after repeating isolation, image delivery and cleanup validation.

Every native episode retains `actions.jsonl`, `audit-root.txt`, timestamped PNG frames, `recording.json`, lossless `screen.mkv`, saved artifacts, verifier evidence, and `result.json`. Keep failures. A bootstrap failure is infrastructure evidence, not an agent attempt. The scripted gold/adversarial files under `evidence/native` are verifier tests, not agent trajectories.

## Rebuild and rerun native grading fixtures

These commands use trusted scripting on the setup/verifier machine and must never be offered to an agent:

```sh
uv run python scripts/build_numbers.py
uv run python scripts/build_numbers.py --gold --instances ar-01
uv run python scripts/build_campaign.py
uv run python scripts/build_campaign_release.py
uv run python scripts/native_fixtures.py numbers
uv run python scripts/native_fixtures.py gimp
uv run python scripts/release_fixtures.py --output episodes/native-release-fixtures
```

The original builders and tasks preserve the historical `receivables/ar-*`, `campaign/winter-01`, and `campaign/release-01` evidence. Current task builders are:

```sh
uv run python scripts/build_receivables_close.py
uv run python scripts/build_campaign_release.py \
  --spec src/macos_agent_workbench/task_specs/campaign_refinement.json \
  --output assets/campaign-refinement
uv run python scripts/refinement_fixtures.py --output episodes/native-refinement-fixtures
```

The Numbers builder creates three distinct native starts. Its `--gold` option creates financial formulas only; the two genuine reference pivots are authored in Numbers using the published Brief definitions, then inspected read-only and refreshed natively. [Apple's Numbers guide](https://support.apple.com/en-gu/guide/numbers/tan7f62056cf/16.0/mac/1.0) describes pivot creation. The retained reference workbooks and native calibration evidence include genuine pivot identity, whole-table source binding, filters, two measures, stale saved caches and refresh probes. `scripts/close_native_fixtures.py` runs the reference/negative matrix inside a disposable verifier, never inside rollout.

The GIMP builder creates the three-format master and seven gold deliverables plus private mask references. See [the current work order](campaign-refinement.md). Do not copy golds, alpha references, source oracles or verifier metadata into rollout; provisioning explicitly stages only the selected starting workbooks and masters.

To migrate an already provisioned worker without changing its selected images, use a fresh revision and output paths:

```sh
uv run python scripts/provision_task_revision.py --config .local/worker.json \
  --revision TASK_REVISION --output-config .local/worker-candidate.json \
  --artifacts evidence/vm/TASK_REVISION
uv run python scripts/native_close_lifecycle.py --config .local/worker-candidate.json \
  --gold evidence/native/numbers-close/gold/close-01-package.numbers \
  --artifacts evidence/vm/TASK_REVISION/numbers-lifecycle
uv run python scripts/native_release_lifecycle.py --config .local/worker-candidate.json \
  --instance release-02 --artifacts evidence/vm/TASK_REVISION/gimp-lifecycle
```

Use a lowercase revision name in those commands. Migration verifies real capture/events initially, after reboot and in a fresh clone. The Numbers lifecycle checks all three initial states, package collection, formula/pivot grading, dirty reset, cached evaluation and cleanup. The GIMP lifecycle checks seven-file collection and grading, then an empty-output fresh reset. These are explicitly trusted fixtures. Run the genuine serial batch only after certification and lifecycle checks pass; it records frozen source/certificate hashes, actual model/tool inventory, action/time budgets, audits, full video decoding and final worker state.

The hardened GIMP launch uses `--console-messages`, which sends preference-write warnings to process logs instead of displaying modal dialogs. It exposes no interpreter or console window. `show-welcome-dialog` and update checks are disabled in the root-owned configuration.

Run `uv run python scripts/native_lifecycle.py --config .local/worker.json --artifacts evidence/vm/lifecycle` on sealed images to test native policy gating, cached evaluation, dirty reset, cross-instance isolation, action limits, and cleanup. This is an explicitly trusted adversarial test, not an agent attempt.
