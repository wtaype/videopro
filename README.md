# VideoPro

VideoPro is a local educational tool for experimenting with video watermark/text cleanup workflows using Python, FFmpeg and OpenCV.

> Educational and authorized-use notice: this project is intended for learning, research, and editing media you own or have explicit permission to modify. Do not use it to remove ownership marks, credits, watermarks, or identifiers from third-party content without authorization.

## What It Does

- Runs a local web app at `http://127.0.0.1:5000`.
- Lets you upload or drag a video into the browser.
- Lets you select one rectangular cleanup zone.
- Preserves video resolution, FPS and audio when exporting.
- Downloads the processed file using the original filename.
- Saves UI settings in browser `localStorage` under the key `wiVideo`.

Current web modes:

- `Delogo`: FFmpeg's delogo filter for fixed marks. Good first try.
- `Rectangulo`: OpenCV inpainting over the whole selected rectangle.
- `Clonar`: copies a nearby similar region automatically and blends it over the selected zone.

## Requirements

- Windows, macOS or Linux with Python 3.10+.
- FFmpeg and FFprobe available in `PATH`.
- Python packages from `requirements.txt`.

Install dependencies:

```powershell
pip install -r requirements.txt
```

On this Windows machine, if the `python` alias fails, use the installed Python directly:

```powershell
C:\Users\wilde\AppData\Local\Programs\Python\Python314\python.exe -m pip install --target .vendor -r requirements.txt
```

Or run:

```powershell
install_deps.bat
```

## Web App

Start the local web app:

```powershell
run_web.bat
```

Open:

```text
http://127.0.0.1:5000
```

Basic workflow:

1. Select or drag a video.
2. Adjust the cleanup zone if needed.
3. Choose `Delogo`, `Rectangulo`, or `Clonar`.
4. Click `Procesar`.
5. Review `Resultado`.
6. Download the processed video.

Keyboard shortcut:

- `Space`: play/pause preview.

## CLI Usage

Manual rectangle:

```powershell
python videopro.py manual input.mp4 output.mp4 --rect 120,640,520,90
```

Manual visual selector:

```powershell
python videopro.py manual input.mp4 output.mp4 --select-roi
```

Automatic text-like detection:

```powershell
python videopro.py auto input.mp4 output.mp4 --search-rect 0,620,1920,180
```

Clone mode helper:

```powershell
python patch_clone.py input.mp4 output.mp4 --target 830,1740,250,180 --source 540,1740,250,180 --feather 8 --crf 16
```

## Important Git Notes

This repository intentionally ignores:

- Uploaded videos.
- Processed videos.
- Preview frames.
- Work folders.
- `.vendor` and virtual environments.

Keep only source code, templates, scripts and documentation in git. Do not commit real client/company videos.

## Quality Notes

OpenCV and FFmpeg cleanup can work well for simple fixed text, sky, water, walls, and soft backgrounds. It can leave artifacts when text crosses faces, hands, detailed objects, logos, or fast motion.

For higher-end future versions, consider AI/video inpainting models such as LaMa/iopaint, ProPainter, E2FGVI or similar tools.

