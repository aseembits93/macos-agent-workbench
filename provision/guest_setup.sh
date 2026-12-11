#!/bin/bash
# GUEST ONLY. Trusted image provisioning; never call this on the personal host.
set -euo pipefail
mode="${1:?usage: guest_setup.sh rollout|verifier}"
test "$(id -u)" = 0
test -f /var/tmp/AGENT_WORKBENCH_DISPOSABLE_VM
case "$mode" in rollout|verifier) ;; *) exit 64 ;; esac

root=/Library/AgentWorkbench
mkdir -p "$root"
test -x "$root/venv/bin/python3"
test -d /Applications/CuaDriver.app
test -d /Applications/GIMP.app
test -d '/Applications/Numbers Creator Studio.app'

# A separate standard GUI account holds task data and no lifecycle credentials.
if ! id agent >/dev/null 2>&1; then
    /usr/sbin/sysadminctl -addUser agent -fullName 'AgentWorkbench Task User' -password "${AGENT_WORKBENCH_AGENT_PASSWORD:?Supply initial disposable guest password}"
fi
/usr/sbin/dseditgroup -o edit -d agent -t user admin 2>/dev/null || true
agent_uid="$(id -u agent)"
mkdir -p /Users/agent/Desktop/output /Users/agent/Library/Preferences
chown -R agent:staff /Users/agent
launchctl asuser "$agent_uid" sudo -H -u agent defaults write NSGlobalDomain AppleLocale en_US
launchctl asuser "$agent_uid" sudo -H -u agent defaults write NSGlobalDomain AppleLanguages -array en
launchctl asuser "$agent_uid" sudo -H -u agent defaults write NSGlobalDomain AppleInterfaceStyle -string Light
launchctl asuser "$agent_uid" sudo -H -u agent defaults write com.apple.finder AppleShowAllExtensions -bool true
launchctl asuser "$agent_uid" sudo -H -u agent defaults write com.apple.dock autohide -bool true
launchctl asuser "$agent_uid" sudo -H -u agent defaults write com.apple.screensaver idleTime -int 0
launchctl asuser "$agent_uid" sudo -H -u agent defaults write NSGlobalDomain NSAutomaticSpellingCorrectionEnabled -bool false
launchctl asuser "$agent_uid" sudo -H -u agent defaults write NSGlobalDomain NSAutomaticQuoteSubstitutionEnabled -bool false
launchctl asuser "$agent_uid" sudo -H -u agent defaults write NSGlobalDomain NSAutomaticDashSubstitutionEnabled -bool false
launchctl asuser "$agent_uid" sudo -H -u agent defaults write NSGlobalDomain NSQuitAlwaysKeepsWindows -bool false
launchctl asuser "$agent_uid" sudo -H -u agent defaults write com.apple.loginwindow TALLogoutSavesState -bool false
launchctl asuser "$agent_uid" sudo -H -u agent defaults write com.apple.loginwindow LoginwindowLaunchesRelaunchApps -bool false
# macOS systemsetup names its fixed zero-offset zone GMT (UTC is rejected).
/usr/sbin/systemsetup -settimezone GMT
/usr/bin/pmset -a displaysleep 0 sleep 0 disksleep 0

# Disable Spotlight, Mission Control, and application switching shortcuts.
"$root/venv/bin/python3" - <<'PY'
import plistlib,pathlib
p=pathlib.Path('/Users/agent/Library/Preferences/com.apple.symbolichotkeys.plist')
d=plistlib.loads(p.read_bytes()) if p.exists() else {}
s=d.setdefault('AppleSymbolicHotKeys',{})
for key in ['32','33','34','35','36','37','60','61','64','65','79','80','81','82','118','119','120']:
 s.setdefault(key,{})['enabled']=False
p.write_bytes(plistlib.dumps(d))
PY

# SSH is management-only. Remove factory password authentication before sealing.
mkdir -p /etc/ssh/sshd_config.d
cat > /etc/ssh/sshd_config.d/90-macos_agent_workbench.conf <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
AllowUsers lume
EOF

if [ "$mode" = rollout ]; then
    # Remove every executable interpreter/console plug-in, not just its menu label.
    "$root/venv/bin/python3" - <<'PY'
from pathlib import Path
import shutil
root=Path('/Applications/GIMP.app/Contents')
for parent in root.glob('**/gimp/*/plug-ins'):
 for item in parent.iterdir():
  if (any(s in item.name.lower() for s in ['python','script-fu','console','eval'])
      or item.suffix == '.py' or (item.is_dir() and any(item.rglob('*.py')))):
   shutil.rmtree(item) if item.is_dir() else item.unlink()
for item in root.glob('**/gimp/*/scripts'):
 shutil.rmtree(item)
PY
    # The retained GIMP executable cannot discover agent-owned plug-ins or scripts.
    mkdir -p '/Users/agent/Library/Application Support/GIMP/3.2' '/Users/agent/Library/Application Support/GIMP/3.0'
    for version in 3.0 3.2; do
        cat > "/Users/agent/Library/Application Support/GIMP/$version/gimprc" <<'EOF'
(plug-in-path "/Applications/GIMP.app/Contents/lib/gimp/3.0/plug-ins")
(script-fu-path "/Library/AgentWorkbench/empty-scripts")
(config-version "3.2.8")
(prev-language "en")
(check-updates no)
(show-welcome-dialog no)
EOF
    done
    mkdir -p "$root/empty-scripts"
    chown -R root:wheel /Applications/CuaDriver.app /Applications/GIMP.app '/Applications/Numbers Creator Studio.app' "$root"
    chmod -R go-w /Applications/CuaDriver.app /Applications/GIMP.app '/Applications/Numbers Creator Studio.app' "$root"
    chmod 700 "$root/tasks"
    /usr/bin/codesign --force --deep --sign - /Applications/GIMP.app
    # Protect every ancestor against renaming/replacing root-owned GIMP preferences.
    chown root:wheel /Users/agent /Users/agent/Library '/Users/agent/Library/Application Support'
    chown -R root:wheel '/Users/agent/Library/Application Support/GIMP'
    chmod -R go-w '/Users/agent/Library/Application Support/GIMP'
    chmod 755 /Users/agent /Users/agent/Library '/Users/agent/Library/Application Support'
    chown root:wheel /Users/agent/Desktop
    chmod 755 /Users/agent/Desktop
    chown agent:staff /Users/agent/Desktop/output
    cp -R "$root/AgentWorkbenchMonitor.app" /Applications/
    cp "$root/ai.macosagentworkbench.monitor.plist" /Library/LaunchDaemons/
    chown -R root:wheel /Applications/AgentWorkbenchMonitor.app /Library/LaunchDaemons/ai.macosagentworkbench.monitor.plist
    chmod -R go-w /Applications/AgentWorkbenchMonitor.app
    chmod 644 /Library/LaunchDaemons/ai.macosagentworkbench.monitor.plist
    touch "$root/PROVISIONING_CONSENT"
    launchctl bootstrap system /Library/LaunchDaemons/ai.macosagentworkbench.monitor.plist
    touch "$root/ROLLOUT_IMAGE"
else
    mkdir -p /Library/AgentWorkbenchVerifier
    touch /Library/AgentWorkbenchVerifier/VERIFIER_IMAGE
fi
printf '%s\n' 'Provisioned. Complete GUI login/TCC and native certification before sealing the golden image.'
