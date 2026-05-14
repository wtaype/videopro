from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
import sys
from pathlib import Path

VENDOR_DIR = Path(__file__).resolve().parent / ".vendor"
if VENDOR_DIR.exists():
    sys.path.insert(0, str(VENDOR_DIR))

import cv2
import numpy as np
from tqdm import tqdm


def run(cmd: list[str]) -> str:
    return subprocess.run(cmd, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


def rect(value: str) -> tuple[int, int, int, int]:
    parts = [int(float(p.strip())) for p in value.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("Usa x,y,w,h")
    return tuple(parts)


def probe(path: Path) -> tuple[float, bool]:
    data = json.loads(
        run(
            [
                "ffprobe",
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_streams",
                str(path),
            ]
        )
    )
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    num, den = video.get("avg_frame_rate", "30/1").split("/")
    fps = float(num) / float(den)
    has_audio = any(s["codec_type"] == "audio" for s in data["streams"])
    return fps, has_audio


def feather_mask(h: int, w: int, feather: int) -> np.ndarray:
    mask = np.ones((h, w), dtype=np.float32)
    if feather <= 0:
        return mask[..., None]
    yy, xx = np.mgrid[0:h, 0:w]
    dist = np.minimum.reduce([xx, yy, w - 1 - xx, h - 1 - yy]).astype(np.float32)
    mask = np.clip(dist / feather, 0, 1)
    mask = cv2.GaussianBlur(mask, (feather * 2 + 1, feather * 2 + 1), 0)
    return mask[..., None]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--target", type=rect, required=True)
    parser.add_argument("--source", type=rect, required=True)
    parser.add_argument("--feather", type=int, default=24)
    parser.add_argument("--crf", type=int, default=16)
    parser.add_argument("--preset", default="slow")
    args = parser.parse_args()

    fps, has_audio = probe(args.input)
    tx, ty, tw, th = args.target
    sx, sy, sw, sh = args.source
    alpha = feather_mask(th, tw, args.feather)

    temp_root = Path(tempfile.mkdtemp(prefix="videopro_clone_"))
    frames_dir = temp_root / "frames"
    frames_dir.mkdir(parents=True)

    cap = cv2.VideoCapture(str(args.input))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    index = 0
    try:
        with tqdm(total=total or None, desc="Clonando zona", unit="frame") as progress:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                source = frame[sy : sy + sh, sx : sx + sw]
                if source.shape[:2] != (th, tw):
                    source = cv2.resize(source, (tw, th), interpolation=cv2.INTER_CUBIC)
                target = frame[ty : ty + th, tx : tx + tw].astype(np.float32)
                blended = source.astype(np.float32) * alpha + target * (1.0 - alpha)
                frame[ty : ty + th, tx : tx + tw] = np.clip(blended, 0, 255).astype(np.uint8)
                cv2.imwrite(str(frames_dir / f"frame_{index:08d}.png"), frame)
                index += 1
                progress.update(1)
    finally:
        cap.release()

    cmd = [
        "ffmpeg",
        "-y",
        "-framerate",
        f"{fps:.8f}",
        "-i",
        str(frames_dir / "frame_%08d.png"),
    ]
    if has_audio:
        cmd += ["-i", str(args.input), "-map", "0:v:0", "-map", "1:a?", "-c:a", "copy"]
    else:
        cmd += ["-map", "0:v:0"]
    cmd += [
        "-c:v",
        "libx264",
        "-crf",
        str(args.crf),
        "-preset",
        args.preset,
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(args.output),
    ]
    subprocess.run(cmd, check=True)
    shutil.rmtree(temp_root, ignore_errors=True)


if __name__ == "__main__":
    main()
