from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

VENDOR_DIR = Path(__file__).resolve().parent / ".vendor"
if VENDOR_DIR.exists():
    sys.path.insert(0, str(VENDOR_DIR))

import cv2
import numpy as np
from tqdm import tqdm


@dataclass(frozen=True)
class VideoInfo:
    width: int
    height: int
    fps: float
    frame_count: int
    duration: float
    has_audio: bool


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    def clipped(self, width: int, height: int) -> "Rect":
        x = max(0, min(self.x, width - 1))
        y = max(0, min(self.y, height - 1))
        w = max(1, min(self.w, width - x))
        h = max(1, min(self.h, height - y))
        return Rect(x, y, w, h)


def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def require_tool(name: str) -> None:
    if shutil.which(name) is None:
        raise SystemExit(f"No encontre '{name}' en PATH. Instala/configura {name} antes de continuar.")


def parse_rect(value: str) -> Rect:
    parts = [p.strip() for p in value.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("Usa formato x,y,w,h")
    try:
        x, y, w, h = [int(float(p)) for p in parts]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Los valores del rectangulo deben ser numeros") from exc
    if w <= 0 or h <= 0:
        raise argparse.ArgumentTypeError("w y h deben ser mayores que 0")
    return Rect(x, y, w, h)


def ffprobe_info(input_path: Path) -> VideoInfo:
    require_tool("ffprobe")
    raw = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(input_path),
        ]
    ).stdout
    data = json.loads(raw)
    video_stream = next((s for s in data["streams"] if s.get("codec_type") == "video"), None)
    if video_stream is None:
        raise SystemExit("El archivo no contiene stream de video.")

    fps_expr = video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate") or "0/1"
    num, den = fps_expr.split("/")
    fps = float(num) / float(den) if float(den) else 0.0
    if fps <= 0:
        fps = 30.0

    frame_count = int(video_stream.get("nb_frames") or 0)
    duration = float(video_stream.get("duration") or data.get("format", {}).get("duration") or 0)
    if frame_count <= 0 and duration > 0:
        frame_count = int(math.ceil(duration * fps))

    return VideoInfo(
        width=int(video_stream["width"]),
        height=int(video_stream["height"]),
        fps=fps,
        frame_count=frame_count,
        duration=duration,
        has_audio=any(s.get("codec_type") == "audio" for s in data["streams"]),
    )


def read_frame(input_path: Path, frame_index: int = 0) -> np.ndarray:
    cap = cv2.VideoCapture(str(input_path))
    if not cap.isOpened():
        raise SystemExit(f"No pude abrir el video: {input_path}")
    cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise SystemExit("No pude leer un frame del video.")
    return frame


def select_roi(input_path: Path, frame_index: int) -> Rect:
    frame = read_frame(input_path, frame_index)
    display = frame.copy()
    title = "Selecciona texto/marca de agua y presiona Enter"
    roi = cv2.selectROI(title, display, showCrosshair=True, fromCenter=False)
    cv2.destroyWindow(title)
    x, y, w, h = [int(v) for v in roi]
    if w <= 0 or h <= 0:
        raise SystemExit("No seleccionaste un area valida.")
    return Rect(x, y, w, h)


def postprocess_mask(mask: np.ndarray, grow: int, blur: int) -> np.ndarray:
    if grow > 0:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow * 2 + 1, grow * 2 + 1))
        mask = cv2.dilate(mask, kernel, iterations=1)
    if blur > 0:
        k = blur * 2 + 1
        mask = cv2.GaussianBlur(mask, (k, k), 0)
        _, mask = cv2.threshold(mask, 12, 255, cv2.THRESH_BINARY)
    return mask.astype(np.uint8)


def rect_mask(width: int, height: int, rect: Rect, grow: int, blur: int) -> np.ndarray:
    rect = rect.clipped(width, height)
    mask = np.zeros((height, width), dtype=np.uint8)
    mask[rect.y : rect.y + rect.h, rect.x : rect.x + rect.w] = 255
    return postprocess_mask(mask, grow, blur)


def text_like_mask(frame: np.ndarray, search_rect: Rect | None, min_area: int, max_area_ratio: float) -> np.ndarray:
    height, width = frame.shape[:2]
    full_mask = np.zeros((height, width), dtype=np.uint8)
    region_rect = (search_rect or Rect(0, 0, width, height)).clipped(width, height)
    roi = frame[region_rect.y : region_rect.y + region_rect.h, region_rect.x : region_rect.x + region_rect.w]

    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)

    # Text and watermark strokes often appear as thin high-contrast structures.
    kernel_w = max(9, (min(region_rect.w, region_rect.h) // 80) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kernel_w, kernel_w))
    bright = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel)
    dark = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel)
    contrast = cv2.max(bright, dark)

    _, binary = cv2.threshold(contrast, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 3)))
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2)))

    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    max_area = region_rect.w * region_rect.h * max_area_ratio
    clean = np.zeros_like(binary)
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        area = cv2.contourArea(contour)
        aspect = w / max(h, 1)
        if area < min_area or area > max_area:
            continue
        if h < 4 or w < 4:
            continue
        if aspect > 40:
            continue
        cv2.drawContours(clean, [contour], -1, 255, thickness=cv2.FILLED)

    full_mask[
        region_rect.y : region_rect.y + region_rect.h,
        region_rect.x : region_rect.x + region_rect.w,
    ] = clean
    return full_mask


def build_static_auto_mask(
    input_path: Path,
    info: VideoInfo,
    search_rect: Rect | None,
    sample_every: int,
    max_samples: int,
    min_area: int,
    max_area_ratio: float,
    grow: int,
    blur: int,
) -> np.ndarray:
    cap = cv2.VideoCapture(str(input_path))
    if not cap.isOpened():
        raise SystemExit(f"No pude abrir el video: {input_path}")

    accumulator = np.zeros((info.height, info.width), dtype=np.float32)
    sampled = 0
    total = info.frame_count if info.frame_count > 0 else int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    step = max(1, sample_every)
    indexes = range(0, max(total, 1), step)

    for frame_index in tqdm(indexes, desc="Analizando texto", unit="frame"):
        if sampled >= max_samples:
            break
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
        ok, frame = cap.read()
        if not ok:
            continue
        mask = text_like_mask(frame, search_rect, min_area, max_area_ratio)
        accumulator += (mask > 0).astype(np.float32)
        sampled += 1

    cap.release()
    if sampled == 0:
        raise SystemExit("No pude muestrear frames para crear mascara automatica.")

    threshold = max(1.0, sampled * 0.20)
    stable = np.where(accumulator >= threshold, 255, 0).astype(np.uint8)
    return postprocess_mask(stable, grow, blur)


def inpaint_frame(frame: np.ndarray, mask: np.ndarray, method: str, radius: int) -> np.ndarray:
    flag = cv2.INPAINT_TELEA if method == "telea" else cv2.INPAINT_NS
    return cv2.inpaint(frame, mask, radius, flag)


def encode_video_with_audio(
    input_path: Path,
    frames_dir: Path,
    output_path: Path,
    fps: float,
    has_audio: bool,
    crf: int,
    preset: str,
) -> None:
    require_tool("ffmpeg")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pattern = str(frames_dir / "frame_%08d.png")
    cmd = [
        "ffmpeg",
        "-y",
        "-framerate",
        f"{fps:.8f}",
        "-i",
        pattern,
    ]
    if has_audio:
        cmd += ["-i", str(input_path), "-map", "0:v:0", "-map", "1:a?", "-c:a", "copy"]
    else:
        cmd += ["-map", "0:v:0"]
    cmd += [
        "-c:v",
        "libx264",
        "-crf",
        str(crf),
        "-preset",
        preset,
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    try:
        run(cmd)
    except subprocess.CalledProcessError as exc:
        print(exc.stderr, file=sys.stderr)
        raise SystemExit("FFmpeg fallo al recomponer el video.") from exc


def process_video(
    input_path: Path,
    output_path: Path,
    info: VideoInfo,
    mask_provider,
    method: str,
    radius: int,
    crf: int,
    preset: str,
    keep_workdir: bool,
    workdir: Path | None,
) -> Path:
    temp_root = workdir or Path(tempfile.mkdtemp(prefix="videopro_"))
    frames_dir = temp_root / "clean_frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    cap = cv2.VideoCapture(str(input_path))
    if not cap.isOpened():
        raise SystemExit(f"No pude abrir el video: {input_path}")

    total = info.frame_count if info.frame_count > 0 else int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    written = 0
    try:
        with tqdm(total=total or None, desc="Limpiando video", unit="frame") as progress:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                mask = mask_provider(frame, written)
                clean = inpaint_frame(frame, mask, method, radius)
                cv2.imwrite(str(frames_dir / f"frame_{written:08d}.png"), clean)
                written += 1
                progress.update(1)
    finally:
        cap.release()

    if written == 0:
        raise SystemExit("No se proceso ningun frame.")

    encode_video_with_audio(input_path, frames_dir, output_path, info.fps, info.has_audio, crf, preset)

    if not keep_workdir and workdir is None:
        shutil.rmtree(temp_root, ignore_errors=True)
    elif keep_workdir:
        print(f"Frames temporales conservados en: {temp_root}")

    return output_path


def add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("input", type=Path, help="Video de entrada")
    parser.add_argument("output", type=Path, help="Video de salida")
    parser.add_argument("--method", choices=["telea", "ns"], default="telea")
    parser.add_argument("--radius", type=int, default=3, help="Radio de inpainting")
    parser.add_argument("--mask-grow", type=int, default=6, help="Pixeles para expandir mascara")
    parser.add_argument("--mask-blur", type=int, default=2, help="Suavizado de borde de mascara")
    parser.add_argument("--crf", type=int, default=18, help="Calidad H.264: 16-20 suele ser pro")
    parser.add_argument("--preset", default="slow", help="Preset x264: medium, slow, veryslow")
    parser.add_argument("--keep-workdir", action="store_true")
    parser.add_argument("--workdir", type=Path, default=None)
    parser.add_argument("--save-mask", type=Path, default=None, help="Guardar mascara PNG para revisar")


def cmd_manual(args: argparse.Namespace) -> None:
    input_path = args.input.resolve()
    output_path = args.output.resolve()
    info = ffprobe_info(input_path)

    rect = args.rect
    if args.select_roi:
        rect = select_roi(input_path, args.frame)
        print(f"ROI seleccionado: {rect.x},{rect.y},{rect.w},{rect.h}")
    if rect is None:
        raise SystemExit("En modo manual usa --rect x,y,w,h o --select-roi.")

    if args.mask_mode == "text":
        ref_frame = read_frame(input_path, args.frame)
        raw_mask = text_like_mask(ref_frame, rect, args.min_area, args.max_area_ratio)
        mask = postprocess_mask(raw_mask, args.mask_grow, args.mask_blur)
    else:
        mask = rect_mask(info.width, info.height, rect, args.mask_grow, args.mask_blur)

    if args.save_mask:
        args.save_mask.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(args.save_mask), mask)
        print(f"Mascara guardada: {args.save_mask.resolve()}")

    process_video(
        input_path,
        output_path,
        info,
        lambda _frame, _index: mask,
        args.method,
        args.radius,
        args.crf,
        args.preset,
        args.keep_workdir,
        args.workdir,
    )
    print(f"Listo: {output_path}")


def cmd_auto(args: argparse.Namespace) -> None:
    input_path = args.input.resolve()
    output_path = args.output.resolve()
    info = ffprobe_info(input_path)
    search_rect = args.search_rect.clipped(info.width, info.height) if args.search_rect else None

    if args.dynamic:
        def provider(frame: np.ndarray, _index: int) -> np.ndarray:
            mask = text_like_mask(frame, search_rect, args.min_area, args.max_area_ratio)
            return postprocess_mask(mask, args.mask_grow, args.mask_blur)

        if args.save_mask:
            first_mask = provider(read_frame(input_path, 0), 0)
            args.save_mask.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(args.save_mask), first_mask)
            print(f"Mascara del primer frame guardada: {args.save_mask.resolve()}")
    else:
        mask = build_static_auto_mask(
            input_path,
            info,
            search_rect,
            args.sample_every,
            args.max_samples,
            args.min_area,
            args.max_area_ratio,
            args.mask_grow,
            args.mask_blur,
        )
        if args.save_mask:
            args.save_mask.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(args.save_mask), mask)
            print(f"Mascara guardada: {args.save_mask.resolve()}")
        provider = lambda _frame, _index: mask

    process_video(
        input_path,
        output_path,
        info,
        provider,
        args.method,
        args.radius,
        args.crf,
        args.preset,
        args.keep_workdir,
        args.workdir,
    )
    print(f"Listo: {output_path}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Remueve texto/marca de agua en videos propios con OpenCV inpainting y FFmpeg."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    manual = subparsers.add_parser("manual", help="Usar una zona fija seleccionada manualmente")
    add_common_args(manual)
    manual.add_argument("--rect", type=parse_rect, default=None, help="Zona x,y,w,h")
    manual.add_argument("--select-roi", action="store_true", help="Seleccionar zona con mouse")
    manual.add_argument("--frame", type=int, default=0, help="Frame usado para --select-roi")
    manual.add_argument("--mask-mode", choices=["solid", "text"], default="solid")
    manual.add_argument("--min-area", type=int, default=8)
    manual.add_argument("--max-area-ratio", type=float, default=0.20)
    manual.set_defaults(func=cmd_manual)

    auto = subparsers.add_parser("auto", help="Detectar texto/marca de agua automaticamente")
    add_common_args(auto)
    auto.add_argument("--search-rect", type=parse_rect, default=None, help="Limitar busqueda a x,y,w,h")
    auto.add_argument("--sample-every", type=int, default=15)
    auto.add_argument("--max-samples", type=int, default=120)
    auto.add_argument("--min-area", type=int, default=8)
    auto.add_argument("--max-area-ratio", type=float, default=0.20)
    auto.add_argument("--dynamic", action="store_true", help="Detectar mascara en cada frame")
    auto.set_defaults(func=cmd_auto)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if not args.input.exists():
        raise SystemExit(f"No existe el video de entrada: {args.input}")
    args.func(args)


if __name__ == "__main__":
    main()
