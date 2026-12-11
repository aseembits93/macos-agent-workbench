"""Only installed in the separate verifier image; expected results stay out of rollout."""
import json
import os
import subprocess
import sys
from pathlib import Path

from macos_agent_workbench.native_verifier import verify_gimp, verify_numbers
from macos_agent_workbench.close_verifier import NativeRefreshUnavailable, verification_diagnostics, verify_close
from macos_agent_workbench.tasks import get_task


def main():
    if not Path("/Library/AgentWorkbenchVerifier/VERIFIER_IMAGE").exists():
        raise RuntimeError("Requires verifier image")
    task = get_task(*sys.argv[1:3])
    root = Path("/Library/AgentWorkbenchVerifier")
    saved = root / "saved"
    work = root / "work"
    # Run app automation as the verifier's GUI user. The image contains no model credentials.
    if os.geteuid() == 0:
        uid = subprocess.check_output(["id", "-u", "agent"], text=True).strip()
        # Fresh virtual displays may restore Retina scaling. Match the rollout's
        # pinned native geometry before launching any verifier application.
        geometry = json.loads(subprocess.check_output(["/bin/launchctl", "asuser", uid,
            "/Library/AgentWorkbench/hm-display", "--set"], text=True, timeout=30))
        if geometry.get("current") != [1440, 900, 1440, 900]:
            raise RuntimeError("Verifier native display geometry unavailable")
        (work / "verifier-display.json").write_text(json.dumps(geometry, indent=2))
        subprocess.run(["chown", "-R", "agent:staff", str(saved), str(work)], check=True)
        os.execv("/bin/launchctl", ["launchctl", "asuser", uid, "/usr/bin/sudo", "-H", "-u", "agent",
                 sys.executable, __file__, *sys.argv[1:]])
    try:
        if task.task_id == "receivables-close":
            result = verify_close(saved / task.deliverables[0], task.source, root, work)
        elif task.task_id == "receivables":
            result = verify_numbers(saved / task.deliverables[0], task.source, root / "numbers.js", work)
        elif task.instance_id in {"release-01", "release-02"}:
            from macos_agent_workbench.release_verifier import verify_release
            assets = "campaign-refinement" if task.instance_id == "release-02" else "campaign-release"
            result = verify_release(saved, task.source, root / assets, root / "gimp_native.py", work)
        else:
            result = verify_gimp(saved / task.deliverables[0], saved / task.deliverables[1],
                                 root / "campaign", root / "gimp_native.py", work)
    except NativeRefreshUnavailable as error:
        result = {"error": "verification_unavailable", "detail": str(error)}
    except subprocess.TimeoutExpired as error:
        result = {"error": "verification_unavailable", "detail": type(error).__name__}
    except subprocess.CalledProcessError as error:
        diagnostic = (error.stderr or b"")
        if isinstance(diagnostic, bytes):
            diagnostic = diagnostic.decode(errors="replace")
        unavailable = any(code in diagnostic for code in ["-1712", "-1743", "-600", "-609"])
        result = {"error": "verification_unavailable" if unavailable else "unreadable_artifact",
                  "detail": type(error).__name__, "native_error": diagnostic[-4000:]}
    except (ValueError, OSError) as error:
        result = {"error": "unreadable_artifact", "detail": type(error).__name__}
    if task.task_id == "receivables-close" and result.get("error") == "verification_unavailable":
        result["diagnostics"] = verification_diagnostics(work)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
