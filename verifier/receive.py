"""Bounded extraction into a fresh verifier, before any submitted document is opened."""
import sys
from pathlib import Path

from macos_agent_workbench.files import MAX_ARTIFACT_BYTES, extract_artifacts

root = Path("/Library/AgentWorkbenchVerifier")
if not (root / "VERIFIER_IMAGE").is_file():
    raise RuntimeError("Requires verifier image")
extract_artifacts(sys.stdin.buffer.read(MAX_ARTIFACT_BYTES + 1), root / "saved",
                  ("receivables-close.numbers", "month-end-close.numbers", "winter-release.xcf", "winter-release.png",
                   "winter-square.xcf", "winter-square.png", "winter-story.xcf", "winter-story.png",
                   "midnight-cutout.png", "winter-banner.xcf", "winter-banner.png", "frost-cutout.png"))
(root / "work").mkdir(exist_ok=False)
