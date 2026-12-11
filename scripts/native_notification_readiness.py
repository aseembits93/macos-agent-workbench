"""Verify notification readiness on fresh clones; trusted tests, not agent attempts."""
import argparse
import asyncio
import json
from pathlib import Path

from macos_agent_workbench import Environment
from macos_agent_workbench.lume import LumeBackend, WorkerConfig
from macos_agent_workbench.policy import InfrastructureError


class UnsuppressedTipsBackend(LumeBackend):
    changed_flags = None

    async def _boot(self, source, name):
        ip = await super()._boot(source, name)
        if source == self.config.golden:
            # Change only this fresh disposable clone, before broker admission.
            # Fault-inject the stored readiness record. This test establishes
            # rejection/cleanup, not actual notification delivery or UI consent.
            script = '''import json,plistlib,subprocess,time
from pathlib import Path
p=Path('/Users/agent/Library/Group Containers/group.com.apple.usernoted/Library/Preferences/group.com.apple.usernoted.plist')
d=plistlib.loads(p.read_bytes())
tips=[app for app in d['apps'] if app.get('bundle-id') == 'com.apple.tips']
assert len(tips) == 1 and not tips[0]['flags'] & (1 << 25)
before=tips[0]['flags']
tips[0]['flags'] |= 1 << 25
# Use the native preferences writer so cfprefsd/usernoted do not overwrite a
# direct file edit with their cached OFF value during subsequent startup.
subprocess.run(['/usr/bin/defaults','import',str(p.with_suffix('')),'-'],
               input=plistlib.dumps(d),check=True)
time.sleep(3)
saved=plistlib.loads(p.read_bytes())
after=next(app['flags'] for app in saved['apps'] if app.get('bundle-id') == 'com.apple.tips')
assert after & (1 << 25)
print(json.dumps({'before':before,'after':after,'writer':'native defaults import'}))
'''
            self.changed_flags = json.loads(await self._ssh(
                ip, "sudo", "launchctl", "asuser", "502", "sudo", "-H", "-u", "agent",
                self.config.guest_python, "-c", script))
        return ip


async def main(args):
    config = WorkerConfig.model_validate_json(args.config.read_text())
    args.artifacts.mkdir(parents=True, exist_ok=False)
    negative = UnsuppressedTipsBackend(config)
    async with Environment(negative, args.artifacts / "unsuppressed") as env:
        try:
            await env.reset("receivables-close", "close-01")
        except InfrastructureError:
            failed = await env.evaluate()
            assert negative.changed_flags is not None
            assert failed.actions == 0 and failed.interaction_policy == "unverified"
            assert failed.termination_reason == "infrastructure_failure" and failed.reward == 0
            assert failed.infrastructure_error is not None
            logs = list((args.artifacts / "unsuppressed").glob("*/broker.log"))
            assert len(logs) == 1 and "notification suppression unavailable" in logs[0].read_text()
        else:
            raise AssertionError("Reset admitted an enabled Tips notification record")
    print("Unsuppressed clone rejected before actions", flush=True)
    configured = LumeBackend(config)
    async with Environment(configured, args.artifacts / "configured") as env:
        observation = await env.reset("receivables-close", "close-01")
        assert observation.action_status != "terminated"
        script = '''import json,os,subprocess
rows=subprocess.check_output(['ps','-axo','uid=,stat=,comm='],text=True).splitlines()
settings=[]
for row in rows:
 fields=row.strip().split(None,2)
 if len(fields)==3 and fields[0]=='502' and 'Z' not in fields[1] and os.path.basename(fields[2])=='System Settings':
  settings.append(fields)
print(json.dumps({'restored_settings_processes':settings}))
'''
        desktop = json.loads(await configured._ssh(
            configured._ip, "sudo", config.guest_python, "-c", script))
        assert not desktop["restored_settings_processes"]
        passed = await env.evaluate()
        assert passed.actions == 0 and passed.infrastructure_error is None
        assert passed.interaction_policy == "passed" and passed.artifact_score == 0
    report = {"kind": "trusted_native_readiness_tests_not_agent_attempts", "status": "passed",
              "golden": config.golden, "verifier": config.verifier,
              "unsuppressed_result": failed.model_dump(),
              "configured_result": passed.model_dump(),
              "configured_desktop": desktop,
              "fault_injected_preference_flags": negative.changed_flags}
    (args.artifacts / "readiness.json").write_text(json.dumps(report, indent=2) + "\n")
    print("Configured fresh clone admitted; both disposable clones cleaned up", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    asyncio.run(main(parser.parse_args()))
