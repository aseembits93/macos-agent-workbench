"""Install the trusted inspector in an existing disposable verifier VM only.

Run with `uv run` so the copied native Python dependencies come from uv.lock.
The rollout image must never receive this payload.
"""
import argparse
import importlib.metadata
import re
import shlex
import subprocess
import sys
import sysconfig
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ip", required=True)
    parser.add_argument("--ssh-key", type=Path, default=ROOT / ".local/ssh/id_ed25519")
    parser.add_argument("--known-hosts", type=Path, default=ROOT / ".local/ssh/known_hosts")
    args = parser.parse_args()
    connection = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ConnectionAttempts=3",
                  "-o", "IPQoS=none", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3",
                  "-o", "StrictHostKeyChecking=yes",
                  "-o", "IdentitiesOnly=yes", "-o", f"UserKnownHostsFile={args.known_hosts}",
                  "-i", str(args.ssh_key)]

    def ssh(*parts):
        return subprocess.check_output(["ssh", *connection, f"lume@{args.ip}",
                                        shlex.join(map(str, parts))], timeout=120)

    ssh("test", "-f", "/Library/AgentWorkbenchVerifier/VERIFIER_IMAGE")
    ssh("test", "!", "-e", "/Library/AgentWorkbench/ROLLOUT_IMAGE")
    guest_python = "/Library/AgentWorkbench/venv/bin/python3"
    version = ssh(guest_python, "-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')").decode().strip()
    if version != f"{sys.version_info.major}.{sys.version_info.minor}":
        raise RuntimeError("Host and guest Python versions must match for native dependency copies")
    package = ROOT / ".cache/provision-stage/verifier.tar"
    package.parent.mkdir(parents=True, exist_ok=True)
    site = Path(sysconfig.get_path("purelib"))
    target = Path(f"AgentWorkbench/venv/lib/python{version}/site-packages")
    with tarfile.open(package, "w") as archive:
        for name in ["pydantic", "pydantic_core", "annotated_types", "typing_inspection",
                     "typing_extensions.py", "PIL"]:
            archive.add(site / name, arcname=str(target / name))
        archive.add(ROOT / "src/macos_agent_workbench", arcname=str(target / "macos_agent_workbench"))
        # Preserve package metadata as well as modules: the read-only pivot
        # reader checks the pinned version at runtime. Include the installed
        # dependency closure, excluding optional development/test extras.
        pending, copied = ["numbers-parser"], set()
        while pending:
            name = pending.pop()
            normalized = name.lower().replace("_", "-")
            if normalized in copied:
                continue
            distribution = importlib.metadata.distribution(name)
            copied.add(normalized)
            for requirement in distribution.requires or []:
                if "extra" in requirement.partition(";")[2]:
                    continue
                dependency = re.match(r"[A-Za-z0-9_.-]+", requirement).group()
                try:
                    importlib.metadata.distribution(dependency)
                except importlib.metadata.PackageNotFoundError:
                    if ";" not in requirement:
                        raise
                else:
                    pending.append(dependency)
            for member in distribution.files or []:
                file = Path(distribution.locate_file(member))
                try:
                    relative = file.resolve().relative_to(site.resolve())
                except ValueError:
                    continue  # No console scripts or paths outside site-packages.
                if file.is_file():
                    archive.add(file, arcname=str(target / relative), recursive=False)
        for source, name in [("verifier/receive.py", "receive.py"),
                             ("verifier/verify.py", "verify.py"),
                             ("scripts/numbers.js", "numbers.js"),
                             ("scripts/receivables_close.js", "receivables_close.js"),
                             ("verifier/pivot-driver-capabilities.yaml", "pivot-driver-capabilities.yaml"),
                             ("scripts/gimp_native.py", "gimp_native.py"),
                             ("assets/campaign", "campaign"),
                             ("assets/campaign-release", "campaign-release"),
                             ("assets/campaign-refinement", "campaign-refinement")]:
            archive.add(ROOT / source, arcname=f"AgentWorkbenchVerifier/{name}")
    subprocess.run(["scp", *connection, str(package), f"lume@{args.ip}:/var/tmp/verifier.tar"], check=True)
    ssh("sudo", "tar", "-xf", "/var/tmp/verifier.tar", "-C", "/Library")
    ssh("sudo", "chown", "-R", "root:wheel", "/Library/AgentWorkbenchVerifier")
    ssh("sudo", "chmod", "-R", "go-w", "/Library/AgentWorkbenchVerifier")
    ssh("sudo", "rm", "/var/tmp/verifier.tar")
    # The verifier starts its own signed driver with native pivot capabilities.
    # Fence the inherited rollout login job before sealing, including cold boots.
    uid = ssh("id", "-u", "agent").decode().strip()
    ssh("sudo", "launchctl", "disable", f"gui/{uid}/ai.macosagentworkbench.driver-login")
    print(ssh(guest_python, "-c", "from macos_agent_workbench.native_verifier import verify_numbers, verify_gimp; from macos_agent_workbench.close_verifier import verify_close; import numbers_parser; print('Verifier imports passed')").decode().strip())


if __name__ == "__main__":
    main()
