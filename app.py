from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict
from pathlib import Path

VENDOR_DIR = Path(__file__).resolve().parent / ".vendor"
if VENDOR_DIR.exists():
    sys.path.insert(0, str(VENDOR_DIR))

import cv2
import numpy as np
from flask import Flask, jsonify, render_template, request, send_file, send_from_directory
from werkzeug.utils import secure_filename

import videopro


BASE_DIR = Path(__file__).resolve().parent
JOBS_DIR = BASE_DIR / "work" / "web_jobs"
JOBS_DIR.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024 * 1024

jobs: dict[str, dict] = {}


def python_exe() -> str:
    return sys.executable


def clamp_int(value: object, default: int, low: int, high: int) -> int:
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, parsed))


def clamp_float(value: object, default: float, low: float, high: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, parsed))


def rect_from_payload(payload: dict, key: str = "rect") -> videopro.Rect:
    raw = payload.get(key) or {}
    return videopro.Rect(
        clamp_int(raw.get("x"), 0, 0, 20000),
        clamp_int(raw.get("y"), 0, 0, 20000),
        clamp_int(raw.get("w"), 1, 1, 20000),
        clamp_int(raw.get("h"), 1, 1, 20000),
    )


def save_preview_frame(video_path: Path, frame_path: Path) -> None:
    frame = videopro.read_frame(video_path, 0)
    cv2.imwrite(str(frame_path), frame)


def encode_delogo(input_path: Path, output_path: Path, rect: videopro.Rect, crf: int, preset: str) -> None:
    rect = rect.clipped(videopro.ffprobe_info(input_path).width, videopro.ffprobe_info(input_path).height)
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_path),
        "-vf",
        f"delogo=x={rect.x}:y={rect.y}:w={rect.w}:h={rect.h}:show=0",
        "-c:v",
        "libx264",
        "-crf",
        str(crf),
        "-preset",
        preset,
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "copy",
        str(output_path),
    ]
    subprocess.run(cmd, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def smart_clone_source(input_path: Path, target: videopro.Rect, info: videopro.VideoInfo) -> videopro.Rect:
    frame = videopro.read_frame(input_path, max(0, info.frame_count // 2))
    target = target.clipped(info.width, info.height)
    sample = frame[target.y : target.y + target.h, target.x : target.x + target.w]
    sample_gray = cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY)
    sample_mean = float(np.mean(sample_gray))
    sample_std = float(np.std(sample_gray))

    gap = max(12, min(target.w, target.h) // 3)
    candidates = [
        videopro.Rect(target.x - target.w - gap, target.y, target.w, target.h),
        videopro.Rect(target.x + target.w + gap, target.y, target.w, target.h),
        videopro.Rect(target.x, target.y - target.h - gap, target.w, target.h),
        videopro.Rect(target.x, target.y + target.h + gap, target.w, target.h),
        videopro.Rect(target.x - target.w - gap, max(0, target.y - target.h // 2), target.w, target.h),
        videopro.Rect(target.x + target.w + gap, max(0, target.y - target.h // 2), target.w, target.h),
    ]

    best: tuple[float, videopro.Rect] | None = None
    for candidate in candidates:
        if candidate.x < 0 or candidate.y < 0:
            continue
        if candidate.x + candidate.w > info.width or candidate.y + candidate.h > info.height:
            continue
        crop = frame[candidate.y : candidate.y + candidate.h, candidate.x : candidate.x + candidate.w]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        mean_delta = abs(float(np.mean(gray)) - sample_mean)
        std_delta = abs(float(np.std(gray)) - sample_std)
        edge_penalty = float(np.mean(cv2.Canny(gray, 80, 160))) / 255.0 * 20.0
        score = mean_delta + std_delta * 0.7 + edge_penalty
        if best is None or score < best[0]:
            best = (score, candidate)

    if best is not None:
        return best[1]

    fallback_x = max(0, min(info.width - target.w, target.x - target.w - gap))
    return videopro.Rect(fallback_x, target.y, target.w, target.h).clipped(info.width, info.height)


def run_clone(input_path: Path, output_path: Path, rect: videopro.Rect, source: videopro.Rect | None, feather: int, crf: int, preset: str) -> None:
    info = videopro.ffprobe_info(input_path)
    target = rect.clipped(info.width, info.height)
    if source is None:
        source = smart_clone_source(input_path, target, info)
    else:
        source = source.clipped(info.width, info.height)

    cmd = [
        python_exe(),
        str(BASE_DIR / "patch_clone.py"),
        str(input_path),
        str(output_path),
        "--target",
        f"{target.x},{target.y},{target.w},{target.h}",
        "--source",
        f"{source.x},{source.y},{source.w},{source.h}",
        "--feather",
        str(feather),
        "--crf",
        str(crf),
        "--preset",
        preset,
    ]
    subprocess.run(cmd, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def run_inpaint(input_path: Path, output_path: Path, payload: dict) -> None:
    info = videopro.ffprobe_info(input_path)
    rect = rect_from_payload(payload).clipped(info.width, info.height)
    mode = payload.get("mode", "solid")
    method = payload.get("method", "telea")
    method = method if method in {"telea", "ns"} else "telea"
    radius = clamp_int(payload.get("radius"), 3, 1, 20)
    grow = clamp_int(payload.get("maskGrow"), 6, 0, 40)
    blur = clamp_int(payload.get("maskBlur"), 1, 0, 20)
    crf = clamp_int(payload.get("crf"), 16, 10, 35)
    preset = payload.get("preset", "slow")
    preset = preset if preset in {"medium", "slow", "veryslow"} else "slow"

    if mode == "solid":
        mask = videopro.rect_mask(info.width, info.height, rect, grow, blur)
        provider = lambda _frame, _index: mask
    elif mode == "text":
        frame_index = clamp_int(payload.get("frame"), 0, 0, max(info.frame_count - 1, 0))
        ref_frame = videopro.read_frame(input_path, frame_index)
        raw_mask = videopro.text_like_mask(ref_frame, rect, 8, 0.25)
        mask = videopro.postprocess_mask(raw_mask, grow, blur)
        provider = lambda _frame, _index: mask
    elif mode == "auto":
        dynamic = bool(payload.get("dynamic"))
        if dynamic:
            def provider(frame: np.ndarray, _index: int) -> np.ndarray:
                raw = videopro.text_like_mask(frame, rect, 8, 0.25)
                return videopro.postprocess_mask(raw, grow, blur)
        else:
            mask = videopro.build_static_auto_mask(input_path, info, rect, 10, 120, 8, 0.25, grow, blur)
            provider = lambda _frame, _index: mask
    elif mode == "color":
        color = payload.get("color") or {}
        rgb = np.array(
            [
                clamp_int(color.get("r"), 255, 0, 255),
                clamp_int(color.get("g"), 255, 0, 255),
                clamp_int(color.get("b"), 255, 0, 255),
            ],
            dtype=np.int16,
        )
        tolerance = clamp_int(payload.get("colorTolerance"), 42, 0, 255)

        def provider(frame: np.ndarray, _index: int) -> np.ndarray:
            roi = frame[rect.y : rect.y + rect.h, rect.x : rect.x + rect.w]
            roi_rgb = cv2.cvtColor(roi, cv2.COLOR_BGR2RGB).astype(np.int16)
            distance = np.linalg.norm(roi_rgb - rgb, axis=2)
            local = np.where(distance <= tolerance, 255, 0).astype(np.uint8)
            mask = np.zeros((info.height, info.width), dtype=np.uint8)
            mask[rect.y : rect.y + rect.h, rect.x : rect.x + rect.w] = local
            return videopro.postprocess_mask(mask, grow, blur)
    else:
        raise ValueError(f"Modo no soportado: {mode}")

    videopro.process_video(
        input_path=input_path,
        output_path=output_path,
        info=info,
        mask_provider=provider,
        method=method,
        radius=radius,
        crf=crf,
        preset=preset,
        keep_workdir=False,
        workdir=None,
    )


def process_job(job_id: str, payload: dict) -> None:
    job = jobs[job_id]
    job["status"] = "running"
    job["message"] = "Procesando"
    job["startedAt"] = time.time()
    input_path = Path(job["inputPath"])
    output_path = Path(job["dir"]) / f"resultado{input_path.suffix or '.mp4'}"

    try:
        mode = payload.get("mode", "solid")
        crf = clamp_int(payload.get("crf"), 16, 10, 35)
        preset = payload.get("preset", "slow")
        preset = preset if preset in {"medium", "slow", "veryslow"} else "slow"

        if mode == "clone":
            source = rect_from_payload(payload, "sourceRect") if payload.get("sourceRect") else None
            run_clone(
                input_path,
                output_path,
                rect_from_payload(payload),
                source,
                clamp_int(payload.get("feather"), 16, 0, 80),
                crf,
                preset,
            )
        elif mode == "delogo":
            encode_delogo(input_path, output_path, rect_from_payload(payload), crf, preset)
        else:
            run_inpaint(input_path, output_path, payload)

        job["status"] = "done"
        job["message"] = "Listo"
        job["outputPath"] = str(output_path)
        job["downloadUrl"] = f"/api/download/{job_id}"
        job["resultUrl"] = f"/media/{job_id}/resultado.mp4"
    except Exception as exc:
        job["status"] = "error"
        job["message"] = str(exc)
    finally:
        job["finishedAt"] = time.time()


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/upload", methods=["POST"])
def upload():
    uploaded = request.files.get("video")
    if uploaded is None or uploaded.filename == "":
        return jsonify({"error": "Selecciona un video"}), 400

    job_id = uuid.uuid4().hex[:12]
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(uploaded.filename).suffix or ".mp4"
    input_path = job_dir / f"input{suffix}"
    uploaded.save(input_path)
    original_name = secure_filename(uploaded.filename) or f"video{suffix}"

    info = videopro.ffprobe_info(input_path)
    frame_path = job_dir / "preview.png"
    save_preview_frame(input_path, frame_path)

    jobs[job_id] = {
        "id": job_id,
        "status": "uploaded",
        "message": "Video cargado",
        "dir": str(job_dir),
        "inputPath": str(input_path),
        "originalName": original_name,
        "info": asdict(info),
    }

    return jsonify(
        {
            "jobId": job_id,
            "status": "uploaded",
            "info": asdict(info),
            "videoUrl": f"/media/{job_id}/{input_path.name}",
            "previewUrl": f"/media/{job_id}/preview.png",
        }
    )


@app.route("/api/process/<job_id>", methods=["POST"])
def process(job_id: str):
    if job_id not in jobs:
        return jsonify({"error": "Trabajo no encontrado"}), 404
    if jobs[job_id]["status"] == "running":
        return jsonify({"error": "Ya hay un proceso corriendo"}), 409
    payload = request.get_json(force=True)
    thread = threading.Thread(target=process_job, args=(job_id, payload), daemon=True)
    thread.start()
    return jsonify({"status": "running"})


@app.route("/api/status/<job_id>")
def status(job_id: str):
    if job_id not in jobs:
        return jsonify({"error": "Trabajo no encontrado"}), 404
    return jsonify(jobs[job_id])


@app.route("/api/download/<job_id>")
def download(job_id: str):
    job = jobs.get(job_id)
    if not job or job.get("status") != "done":
        return jsonify({"error": "Resultado no disponible"}), 404
    return send_file(job["outputPath"], as_attachment=True, download_name=job.get("originalName", "resultado.mp4"))


@app.route("/media/<job_id>/<path:filename>")
def media(job_id: str, filename: str):
    job_dir = JOBS_DIR / job_id
    return send_from_directory(job_dir, filename)


@app.route("/api/clear/<job_id>", methods=["POST"])
def clear(job_id: str):
    job = jobs.pop(job_id, None)
    if job:
        shutil.rmtree(job["dir"], ignore_errors=True)
    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
