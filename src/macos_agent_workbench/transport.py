"""Host-owned MCP process lifetime, independent of the model client's relay."""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import uuid
from pathlib import Path


class OwnedAdapter:
    def __init__(self, directory: Path, command: list[str], environment: dict[str, str]):
        self.socket_path = directory / "episode.sock"
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(self.socket_path))
        self.socket_path.chmod(0o600)
        self.listener.listen(1)
        self.connection = None
        self.disconnected = threading.Event()
        self.write_lock = threading.Lock()
        self.reply_ready = threading.Event()
        self.finish_id = None
        self.reply = None
        self.errors = (directory / "adapter.stderr.log").open("wb")
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self.errors, env=environment, start_new_session=True)
        threading.Thread(target=self._accept, daemon=True).start()
        threading.Thread(target=self._read, daemon=True).start()

    def _write(self, line: bytes) -> None:
        with self.write_lock:
            self.process.stdin.write(line)
            self.process.stdin.flush()

    def _accept(self) -> None:
        try:
            self.connection, _ = self.listener.accept()
            with self.connection.makefile("rb") as stream:
                for line in stream:
                    self._write(line)
        except (OSError, ValueError):
            pass
        finally:
            # Keep the real adapter alive so its owner can finish and clean up.
            self.disconnected.set()

    def _read(self) -> None:
        for line in self.process.stdout:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if self.finish_id is not None and row.get("id") == self.finish_id:
                self.reply = row
                self.reply_ready.set()
            elif self.connection is not None and not self.disconnected.is_set():
                try:
                    self.connection.sendall(line)
                except OSError:
                    self.disconnected.set()

    def finish(self, timeout: float = 600) -> dict:
        self.reply_ready.clear()
        self.reply = None
        self.finish_id = "host-finish-" + uuid.uuid4().hex
        self._write((json.dumps({"jsonrpc": "2.0", "id": self.finish_id,
            "method": "tools/call", "params": {"name": "finish", "arguments": {}}}) + "\n").encode())
        if not self.reply_ready.wait(timeout):
            raise TimeoutError("Owned MCP adapter did not complete terminal evaluation")
        if "error" in self.reply:
            raise RuntimeError("Owned MCP adapter rejected terminal evaluation")
        return self.reply

    def close(self) -> None:
        self.disconnected.set()
        if self.connection is not None:
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.connection.close()
        self.listener.close()
        try:
            with self.write_lock:
                self.process.stdin.close()
            self.process.wait(timeout=30)
        except (BrokenPipeError, subprocess.TimeoutExpired):
            if self.process.poll() is None:
                os.killpg(self.process.pid, signal.SIGTERM)
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait()
        finally:
            self.errors.close()


def relay(path: Path) -> None:
    """Claude owns this byte relay; the harness owns the actual MCP environment."""
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connection.connect(str(path))

    def upload():
        try:
            for line in sys.stdin.buffer:
                connection.sendall(line)
        except OSError:
            pass
        finally:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    threading.Thread(target=upload, daemon=True).start()
    try:
        with connection.makefile("rb") as stream:
            for line in stream:
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
    except OSError:
        pass
    finally:
        connection.close()
