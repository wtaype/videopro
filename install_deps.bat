@echo off
setlocal
set "PYTHON_EXE=python"
if exist "%LocalAppData%\Programs\Python\Python314\python.exe" set "PYTHON_EXE=%LocalAppData%\Programs\Python\Python314\python.exe"
"%PYTHON_EXE%" -m pip install --target .vendor -r requirements.txt

