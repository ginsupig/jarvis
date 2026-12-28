"""Install the optional CPU voice in a separate environment. No API key needed.

Run with: python scripts/setup_kokoro.py
Published runtime: https://github.com/thewh1teagle/kokoro-onnx
Model weights: Kokoro-82M (Apache-2.0); runtime: MIT.
"""
from __future__ import annotations
import hashlib
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"
ASSETS = {
    "kokoro-v1.0.onnx": "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            hasher.update(block)
    return hasher.hexdigest()


def download(folder: Path, name: str, expected: str) -> None:
    target = folder / name
    if target.is_file() and digest(target) == expected:
        print(f"Verified {name}", flush=True)
        return
    partial = target.with_suffix(target.suffix + ".part")
    with urlopen(BASE + name, timeout=60) as source, partial.open("wb") as output:
        while block := source.read(1024 * 1024):
            output.write(block)
    if digest(partial) != expected:
        raise ValueError(f"Checksum mismatch for {name}; existing model was left intact")
    partial.replace(target)
    print(f"Downloaded and verified {name}", flush=True)


def main() -> None:
    environment = ROOT / ".kokoro-venv"
    executable = environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not executable.is_file():
        subprocess.check_call([sys.executable, "-m", "venv", str(environment)])
    subprocess.check_call([str(executable), "-m", "pip", "install", "--disable-pip-version-check",
                           "--index-url", "https://pypi.org/simple", "-r", str(ROOT / "requirements-kokoro.txt")])
    folder = ROOT / "data/voices/kokoro"
    folder.mkdir(parents=True, exist_ok=True)
    for name, expected in ASSETS.items():
        download(folder, name, expected)
    print("Kokoro is installed. Restart Jarvis; auto selects it when no Fish key is set.\n"
          "To select it explicitly, set JARVIS_TTS_BACKEND=kokoro in .env.\n"
          "British voices: JARVIS_KOKORO_VOICE=bm_george or bm_fable.")


if __name__ == "__main__":
    main()
