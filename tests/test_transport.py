import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from macos_agent_workbench.transport import OwnedAdapter


def test_client_relay_exit_does_not_kill_owned_environment():
    # Transport-only subprocess; this is not a native task or a model attempt.
    echo = '''import sys,json
for line in sys.stdin:
    request=json.loads(line)
    print(json.dumps({"jsonrpc":"2.0","id":request["id"],
                      "result":{"method":request["method"]}}),flush=True)
'''
    with tempfile.TemporaryDirectory(prefix="hm-test-", dir="/tmp") as folder:
        adapter = OwnedAdapter(Path(folder), [sys.executable, "-u", "-c", echo], dict(os.environ))
        relay = subprocess.Popen([sys.executable, "-m", "macos_agent_workbench", "relay", "--socket", str(adapter.socket_path)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            relay.stdin.write(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
            relay.stdin.flush()
            assert json.loads(relay.stdout.readline())["result"] == {"method": "ping"}
            relay.stdin.close()
            relay.wait(timeout=5)
            assert adapter.disconnected.wait(5)
            assert adapter.process.poll() is None
            assert adapter.finish(timeout=5)["result"] == {"method": "tools/call"}
        finally:
            if relay.poll() is None:
                relay.kill()
                relay.wait()
            adapter.close()
        assert adapter.process.returncode == 0
