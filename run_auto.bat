@echo off
setlocal
set "PYTHON_EXE=python"
if exist "%LocalAppData%\Programs\Python\Python314\python.exe" set "PYTHON_EXE=%LocalAppData%\Programs\Python\Python314\python.exe"
if "%~2"=="" (
  echo Uso: run_auto.bat input.mp4 output.mp4
  exit /b 1
)
"%PYTHON_EXE%" videopro.py auto "%~1" "%~2" --mask-grow 8 --sample-every 10 --crf 17
