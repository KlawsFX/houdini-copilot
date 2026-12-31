@echo off
rem Houdini Copilot installer launcher. Double-click, or run: install.bat [flags]
rem Finds a Python (py launcher, python, then Houdini's own) and runs install.py.
setlocal
set "PY="
set "ARGS=%*"

rem 1. the Windows py launcher
where py >nul 2>nul && (py -3 -c "import sys" >nul 2>nul && set "PY=py -3")
if defined PY goto run

rem 2. python on PATH (ignore the Microsoft Store stub, it fails this check)
where python >nul 2>nul && (python -c "import sys" >nul 2>nul && set "PY=python")
if defined PY goto run

rem 3. newest Python bundled with Houdini
for /f "delims=" %%D in ('dir /b /ad /o-n "C:\Program Files\Side Effects Software\Houdini *" 2^>nul') do (
    if not defined PY (
        for /d %%P in ("C:\Program Files\Side Effects Software\%%D\python3*") do (
            if exist "%%P\python.exe" if not defined PY set PY="%%P\python.exe"
        )
    )
)
if defined PY goto run

echo No Python found. Install Python 3.12 from https://www.python.org/downloads/
echo (tick "Add python.exe to PATH"), then run this file again.
goto end

:run
%PY% "%~dp0install.py" %ARGS%

:end
echo.
pause
endlocal
