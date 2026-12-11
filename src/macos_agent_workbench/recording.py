"""Timestamped host-owned screenshot recording with lossless Matroska encoding."""
import json
import shutil
import subprocess
from pathlib import Path

from .policy import InfrastructureError


def encode_recording(directory: Path, frames: list[dict]) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not frames:
        raise InfrastructureError("Required host screen recording unavailable")
    # Paths are generated numeric names, never guest- or model-supplied filenames.
    lines = ["ffconcat version 1.0"]
    for index, item in enumerate(frames):
        name = f"frames/{index:06d}.png"
        if item["file"] != name:
            raise InfrastructureError("Unexpected recording frame path")
        duration = max(.01, frames[index + 1]["elapsed"] - item["elapsed"]) if index + 1 < len(frames) else .5
        lines += [f"file {name}", f"duration {duration:.6f}"]
    lines.append(f"file frames/{len(frames)-1:06d}.png")
    (directory / "recording.ffconcat").write_text("\n".join(lines) + "\n")
    (directory / "recording.json").write_text(json.dumps(frames, indent=2))
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-y", "-safe", "1", "-f", "concat",
                    "-i", "recording.ffconcat", "-fps_mode", "vfr", "-c:v", "ffv1", "screen.mkv"],
                   cwd=directory, check=True, timeout=120, capture_output=True)
