@echo off
setlocal
set "PYTHON_EXE=python"
if exist "%LocalAppData%\Programs\Python\Python314\python.exe" set "PYTHON_EXE=%LocalAppData%\Programs\Python\Python314\python.exe"
if "%~2"=="" (
  echo Uso: run_manual.bat input.mp4 output.mp4
  echo Luego selecciona la zona con el mouse y presiona Enter.
  exit /b 1
)
"%PYTHON_EXE%" videopro.py manual "%~1" "%~2" --select-roi --mask-grow 10 --crf 16
