"""Face helper run with Kinoloom's own Python (InsightFace lives there, not in ours).

    <engine python> face_tool.py score --ref a.jpg [--ref b.jpg] img1.png img2.png
        -> {"img1.png": 0.71, "img2.png": null}   mean ArcFace likeness to the refs
    <engine python> face_tool.py boxes video.mp4 1.2 3.5 ...
        -> [{"t": 1.2, "w": 1280, "h": 720, "faces": [[x1, y1, x2, y2], ...]}, ...]

It uses the engine's face_drift module, so the scores match the engine's own
opening-frame and QA scores. The kino driver calls it through kino.avatar.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ENGINE_TOOL = Path(os.environ.get("KINO_ENGINE_ROOT", r"E:\Kinoloom")) / "tool"


def _face_drift():
    sys.path.insert(0, str(ENGINE_TOOL))
    import face_drift  # noqa: PLC0415 - only inside the engine's Python
    if not face_drift.available():
        raise SystemExit("InsightFace is not available in the engine's Python")
    return face_drift


def score(refs: list[str], images: list[str]) -> dict:
    fd = _face_drift()
    cast = {f"r{i}": Path(r) for i, r in enumerate(refs)}
    out = {}
    for img in images:
        sims = [v for v in (fd.likeness(Path(img), cast) or {}).values() if v is not None]
        out[img] = round(sum(sims) / len(sims), 4) if sims else None
    return out


def boxes(video: str, times: list[float]) -> list[dict]:
    fd = _face_drift()
    import cv2  # noqa: PLC0415
    app = fd._app()
    cap = cv2.VideoCapture(video)
    out = []
    try:
        for t in times:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t) * 1000)
            ok, frame = cap.read()
            if not ok:
                continue
            h, w = frame.shape[:2]
            faces = [[round(float(v)) for v in f.bbox[:4]] for f in app.get(frame)
                     if float(getattr(f, "det_score", 1.0)) >= 0.5]
            out.append({"t": t, "w": w, "h": h, "faces": faces})
    finally:
        cap.release()
    return out


def track(video: str, people: dict[str, str], times: list[float]) -> list[dict]:
    """Every face at each time with its likeness to each person:
    [{"t", "w", "h", "faces": [{"box": [...], "sims": {name: sim}}]}]."""
    fd = _face_drift()
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    app = fd._app()
    refs = {}
    for name, path in people.items():
        img = cv2.imread(path)
        found = app.get(img) if img is not None else []
        if found:
            refs[name] = max(found, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1])).normed_embedding
    cap = cv2.VideoCapture(video) if not video.lower().endswith((".png", ".jpg", ".jpeg", ".webp")) else None
    out = []
    try:
        for t in times:
            if cap is None:
                frame = cv2.imread(video)
                ok = frame is not None
            else:
                cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t) * 1000)
                ok, frame = cap.read()
            if not ok:
                continue
            h, w = frame.shape[:2]
            faces = []
            for f in app.get(frame):
                if float(getattr(f, "det_score", 1.0)) < 0.5:
                    continue
                sims = {n: round(float(np.dot(f.normed_embedding, e)), 4) for n, e in refs.items()}
                faces.append({"box": [round(float(v)) for v in f.bbox[:4]], "sims": sims})
            out.append({"t": t, "w": w, "h": h, "faces": faces})
    finally:
        if cap is not None:
            cap.release()
    return out


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "score":
        refs, imgs, i = [], [], 0
        while i < len(rest):
            if rest[i] == "--ref":
                refs.append(rest[i + 1])
                i += 2
            else:
                imgs.append(rest[i])
                i += 1
        print(json.dumps(score(refs, imgs)))
        return 0
    if cmd == "boxes":
        print(json.dumps(boxes(rest[0], [float(x) for x in rest[1:]])))
        return 0
    if cmd == "track":
        # track VIDEO --person NAME=PATH ... --at T1 T2 ...
        video, people, times, i, mode = rest[0], {}, [], 1, ""
        while i < len(rest):
            if rest[i] in ("--person", "--at"):
                mode = rest[i]
            elif mode == "--person":
                n, _, p = rest[i].partition("=")
                people[n] = p
            elif mode == "--at":
                times.append(float(rest[i]))
            i += 1
        print(json.dumps(track(video, people, times)))
        return 0
    print(f"unknown command {cmd}")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
