"""Install the checksum-pinned upstream Lume release into the repository, without sudo."""
import hashlib
import io
import tarfile
import urllib.request
from pathlib import Path

URL = "https://github.com/trycua/cua/releases/download/lume-v0.10.0/lume-0.10.0-darwin-arm64.tar.gz"
SHA256 = "0056182f3cbfa30d89b8d5f9d2c83060c5119a2e8c8e7e97fc3d41eb4a27b080"

data = urllib.request.urlopen(URL, timeout=60).read()
if hashlib.sha256(data).hexdigest() != SHA256:
    raise RuntimeError("Lume archive checksum mismatch")
destination = Path(__file__).resolve().parents[1] / ".local/bin"
destination.mkdir(parents=True, exist_ok=True)
with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
    archive.extractall(destination, filter="data")
print(destination / "lume")

