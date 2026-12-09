"""Chatterbox Multilingual worker. Runs inside its own venv (setup\\08-voice.ps1
-Engine chatterbox), not the driver's stdlib Python.

Reads one JSON job per line on stdin: {"text", "lang", "ref", "out"} and answers
one JSON line on stdout: {"ok": true} or {"error": "..."}. The model loads once.
"""

import json
import sys


def main() -> int:
    import torch
    import torchaudio as ta
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = ChatterboxMultilingualTTS.from_pretrained(device=device, t3_model="v3")
    for raw in sys.stdin:
        try:
            job = json.loads(raw)
            kw = {"language_id": job["lang"]}
            if job.get("ref"):
                kw["audio_prompt_path"] = job["ref"]
            wav = model.generate(job["text"], **kw)
            ta.save(job["out"], wav, model.sr)
            reply = {"ok": True}
        except Exception as e:  # noqa: BLE001 - report every failure to the driver
            reply = {"error": f"{type(e).__name__}: {e}"[:400]}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
