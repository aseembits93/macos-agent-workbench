"""Guest-only trusted setup. Read the disposable agent password from stdin."""
import json
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path('/Library/AgentWorkbench')


def main():
    assert os.geteuid() == 0 and Path('/var/tmp/AGENT_WORKBENCH_DISPOSABLE_VM').exists()
    secret = json.load(sys.stdin)['password']
    assert len(secret) >= 16 and '\n' not in secret
    if subprocess.run(['id', 'agent'], capture_output=True).returncode:
        subprocess.run(['sysadminctl', '-addUser', 'agent', '-fullName', 'AgentWorkbench Task User',
                        '-password', secret], check=True)
    subprocess.run(['bash', str(ROOT/'guest_setup.sh'), 'verifier'], check=True,
                   env=os.environ | {'AGENT_WORKBENCH_AGENT_PASSWORD': secret})
    uid = int(subprocess.check_output(['id', '-u', 'agent']))
    home = Path('/Users/agent')
    preferences = home/'Library/Preferences'
    preferences.mkdir(parents=True, exist_ok=True)
    assistant = Path('/Users/lume/Library/Preferences/com.apple.SetupAssistant.plist')
    if assistant.exists():
        shutil.copy2(assistant, preferences/assistant.name)
    assistant_target = preferences/'com.apple.SetupAssistant.plist'
    assistant_data = plistlib.loads(assistant_target.read_bytes()) if assistant_target.exists() else {}
    build = subprocess.check_output(['sw_vers', '-buildVersion'], text=True).strip()
    version = subprocess.check_output(['sw_vers', '-productVersion'], text=True).strip()
    assistant_data.update({'LastSeenBuddyBuildVersion': build, 'LastSeenBuddyVersion': version,
                          'MiniBuddyShouldLaunchToResumeSetup': False})
    assistant_target.write_bytes(plistlib.dumps(assistant_data))
    p = Path('/Library/Preferences/com.apple.loginwindow.plist')
    data = plistlib.loads(p.read_bytes()) if p.exists() else {}
    data['autoLoginUser'] = 'agent'
    data.setdefault('AccountInfo', {}).pop('FirstLogins', None)
    p.write_bytes(plistlib.dumps(data))
    # macOS autologin's documented obfuscation is confined to the disposable VM.
    # This password is not an SSH credential; the agent remains a standard user.
    key = bytes([0x7d,0x89,0x52,0x23,0xd2,0xbc,0xdd,0xea,0xa3,0xb9,0x1f])
    raw = secret.encode()+b'\0'
    raw += b'\0' * ((12-len(raw)%12)%12)
    password = Path('/etc/kcpassword')
    password.write_bytes(bytes(value ^ key[i % len(key)] for i,value in enumerate(raw)))
    password.chmod(0o600)
    agents = home/'Library/LaunchAgents'
    agents.mkdir(parents=True, exist_ok=True)
    launch = {'Label':'ai.macosagentworkbench.driver-login','RunAtLoad':True,
        'ProgramArguments':['/usr/bin/open','-a','/Applications/CuaDriver.app','--args','serve',
            '--permission-mode','bounded','--capability-manifest',str(ROOT/'driver-capabilities.yaml'),
            '--approve-capability-manifest','--no-overlay'],
        'StandardErrorPath':'/tmp/macos_agent_workbench-driver-launch.log'}
    (agents/'ai.macosagentworkbench.driver-login.plist').write_bytes(plistlib.dumps(launch))
    subprocess.run(['chown','-R',f'{uid}:20',str(home)],check=True)
    print('Standard GUI account and driver startup configured. Reboot, complete guest TCC and app onboarding, then clone the verifier before hardening.')


if __name__ == '__main__':
    main()
