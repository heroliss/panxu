@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
rem Prefer the checkout's venv, then a complete runtime on PATH.
set "PYEXE="
set "PROBE=import sys, webview, psutil, jwt, cryptography; sys.exit(1) if sys.version_info < (3, 10) or 'RS256' not in jwt.algorithms.get_default_algorithms() else print(sys.executable)"
if not exist ".venv\Scripts\python.exe" goto system
".venv\Scripts\python.exe" -B -c "%PROBE%" >nul 2>nul
if errorlevel 1 goto system
set "PYEXE=%CD%\.venv\Scripts\python.exe"
goto source

:system
for /f "delims=" %%i in ('python -B -X "utf8=0" -c "%PROBE%" 2^>nul') do set "PYEXE=%%i"
if not defined PYEXE goto packaged
if not exist "%PYEXE%" goto packaged

:source
for %%d in ("%PYEXE%") do set "PYW=%%~dpdpythonw.exe"
if not exist "%PYW%" goto console
start "" "%PYW%" -B run.py %*
if not errorlevel 1 exit /b 0

:console
"%PYEXE%" -B run.py %*
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%

:packaged
rem A different release may use a different UI or scan policy.
if not exist "dist\PanXu\PanXu.exe" goto missing
if not exist "dist\PanXu\PanXu.files.json" goto missing
if not exist "dist\PanXu\_internal\web\index.html" goto missing
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $index=Get-Content -LiteralPath 'dist\PanXu\PanXu.files.json' -Raw -Encoding UTF8 | ConvertFrom-Json; $line='__version__ = '+[char]39+$index.version+[char]39; if ($index.product -ne 'heroliss.panxu.1' -or (Get-Content -LiteralPath 'panxu\__init__.py') -notcontains $line) { exit 1 }" 2>nul
if errorlevel 1 goto missing
start "" "dist\PanXu\PanXu.exe" %*
exit /b %errorlevel%

:missing
echo PanXu needs Python 3.10+ with its runtime dependencies, or a matching build in dist\PanXu.
echo Run in the project folder: python -m pip install -r requirements.txt
pause
exit /b 1
