"""Isolated Kokoro process. JSON lines in; base64 PCM WAV out; no network."""
from __future__ import annotations
import argparse
import base64
import contextlib
import io
import json
import sys
import wave


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--voices", required=True)
    args = parser.parse_args()
    # Keep provider diagnostics off the framing channel.
    output = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        import numpy as np
        import onnxruntime as rt
        from kokoro_onnx import Kokoro
        options = rt.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        session = rt.InferenceSession(args.model, options, providers=["CPUExecutionProvider"])
        model = Kokoro.from_session(session, args.voices)
    print("READY", file=output, flush=True)
    for line in sys.stdin:
        try:
            request = json.loads(line)
            text = request["text"]
            if not isinstance(text, str) or not text.strip() or len(text) > 8000:
                raise ValueError("text must contain 1 to 8000 characters")
            voice = request.get("voice", "bm_george")
            speed = float(request.get("speed", 1.0))
            if voice not in model.voices or not 0.5 <= speed <= 2.0:
                raise ValueError("unknown voice or speed outside 0.5 to 2.0")
            language = "en-gb" if voice.startswith("b") else "en-us"
            with contextlib.redirect_stdout(sys.stderr):
                samples, rate = model.create(text, voice=voice, speed=speed, lang=language)
            pcm = (np.clip(np.nan_to_num(samples), -1, 1) * 32767).astype("<i2").tobytes()
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(rate)
                wav.writeframes(pcm)
            print(json.dumps({"audio": base64.b64encode(buffer.getvalue()).decode("ascii")}),
                  file=output, flush=True)
        except Exception as error:
            print(json.dumps({"error": type(error).__name__}), file=output, flush=True)


if __name__ == "__main__":
    main()
