"""Optional local neural voice, isolated from Jarvis's Python dependencies."""
from __future__ import annotations
import asyncio
import base64
import json
import logging
import math
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from tts import SynthResult

log = logging.getLogger("jarvis.kokoro")
ROOT = Path(__file__).resolve().parent


@dataclass(frozen=True)
class KokoroConfig:
    python: Path
    model: Path
    voices: Path
    voice: str = "bm_george"
    speed: float = 1.0

    @classmethod
    def from_env(cls) -> "KokoroConfig":
        environment = ROOT / ".kokoro-venv"
        executable = environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        folder = ROOT / "data/voices/kokoro"
        try:
            speed = float(os.getenv("JARVIS_KOKORO_SPEED", "1.0"))
        except ValueError:
            speed = 1.0
        if not math.isfinite(speed) or not 0.5 <= speed <= 2.0:
            speed = 1.0
        voice = os.getenv("JARVIS_KOKORO_VOICE", "bm_george").strip()
        if not re.fullmatch(r"[ab][fm]_[a-z0-9]+", voice):
            voice = "bm_george"
        return cls(
            Path(os.getenv("JARVIS_KOKORO_PYTHON") or executable),
            Path(os.getenv("JARVIS_KOKORO_MODEL") or folder / "kokoro-v1.0.onnx"),
            Path(os.getenv("JARVIS_KOKORO_VOICES") or folder / "voices-v1.0.bin"),
            voice, speed)

    @property
    def ready(self) -> bool:
        return all(path.is_file() for path in (self.python, self.model, self.voices))


def available() -> bool:
    return KokoroConfig.from_env().ready


def select_backend(fish_key: str, windows_available: bool, windows_enabled: bool) -> str:
    """Explicit choice wins; auto prefers configured Fish, then local neural speech."""
    from tts import fish_key_usable
    choice = os.getenv("JARVIS_TTS_BACKEND", "auto").strip().lower()
    if choice == "kokoro":
        return "kokoro" if available() else ""
    if choice == "fish":
        return "fish" if fish_key_usable(fish_key) else ""
    if choice == "windows":
        return "windows" if windows_available and windows_enabled else ""
    if choice != "auto":
        return ""
    if fish_key_usable(fish_key):
        return "fish"
    if available():
        return "kokoro"
    return "windows" if windows_available and windows_enabled else ""


class KokoroSpeech:
    """One persistent CPU worker; serial requests; bounded startup and recovery."""
    def __init__(self, config: KokoroConfig | None = None, timeout: float = 30.0):
        self.config = config or KokoroConfig.from_env()
        self.timeout = timeout
        self._proc = None
        self._lock = asyncio.Lock()

    async def _start(self) -> None:
        if not self.config.ready:
            raise OSError("Kokoro runtime or model files are missing")
        # The offline model does not need the parent's API keys or proxies.
        environment = {key: value for key, value in os.environ.items()
                       if key.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "USERPROFILE"}}
        environment.update(PYTHONUTF8="1", PYTHONNOUSERSITE="1", OMP_NUM_THREADS="4")
        self._proc = await asyncio.create_subprocess_exec(
            str(self.config.python), "-I", "-u", "-X", "utf8", str(ROOT / "kokoro_worker.py"),
            "--model", str(self.config.model), "--voices", str(self.config.voices),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), limit=64 * 1024 * 1024)
        ready = await asyncio.wait_for(self._proc.stdout.readline(), self.timeout)
        if ready.strip() != b"READY":
            raise OSError("Kokoro worker could not load the local model")

    async def start(self) -> bool:
        async with self._lock:
            try:
                if self._proc is None or self._proc.returncode is not None:
                    await self._start()
                return True
            except (OSError, asyncio.TimeoutError):
                await self._close()
                log.warning("Kokoro could not start; check its isolated runtime and model files")
                return False
            except asyncio.CancelledError:
                await self._close()
                raise

    async def synthesize(self, text: str) -> SynthResult | None:
        text = (text or "").strip()
        if not text or len(text) > 8000:
            return None
        async with self._lock:
            started = time.monotonic()
            try:
                if self._proc is None or self._proc.returncode is not None:
                    await self._start()
                request = {"text": text, "voice": self.config.voice, "speed": self.config.speed}
                self._proc.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
                await self._proc.stdin.drain()
                line = await asyncio.wait_for(self._proc.stdout.readline(), self.timeout)
                response = json.loads(line)
                if "error" in response:
                    log.warning("Kokoro could not synthesize a speech chunk")
                    return None
                audio = base64.b64decode(response["audio"], validate=True)
                if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
                    raise ValueError("Kokoro did not return WAV audio")
                elapsed = time.monotonic() - started
                return SynthResult(audio, elapsed, elapsed)
            except asyncio.CancelledError:
                # A cancelled read must not leave an old WAV as the next reply.
                await self._close()
                raise
            except (OSError, asyncio.TimeoutError, ValueError, KeyError, TypeError):
                log.warning("Kokoro speech failed; the worker will restart on the next request")
                await self._close()
                return None

    async def _close(self) -> None:
        process, self._proc = self._proc, None
        if process is not None:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            await process.wait()

    async def close(self) -> None:
        async with self._lock:
            await self._close()
