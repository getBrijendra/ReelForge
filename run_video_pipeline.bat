@echo off
REM Runs run_video_pipeline.py with the repo's .venv, from ReelForge, and
REM writes a timestamped log to ReelForge\logs\.  Any arguments are passed straight
REM through, e.g.:
REM
REM     run_video_pipeline.bat
REM     run_video_pipeline.bat project-day22 --from video
REM     run_video_pipeline.bat --dry-run
REM     run_video_pipeline.bat --channel money_lastmile    (log: pipeline_money_lastmile_*.log)
REM
REM Scheduled by Task Scheduler ("VideoPipeline", daily 20:00 IST); see
REM schedule_video_pipeline.ps1 to (re)create the task.

setlocal
set "PIPELINE_ROOT=%~dp0"
set "PYTHON=%PIPELINE_ROOT%.venv\Scripts\python.exe"
set "LOG_DIR=%PIPELINE_ROOT%logs"

if not exist "%PYTHON%" (
    echo Python environment not found: %PYTHON%
    exit /b 1
)
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

REM Hindi text in scripts/diagrams: keep Python's stdout/stderr and file I/O in UTF-8
REM even when there is no console (Task Scheduler) or the console codepage is cp1252.
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
REM .env (GEMINI_API_KEY, OPENAI_API_KEY) is loaded by the pipeline itself via python-dotenv.

REM Log name: logs\pipeline_YYYYMMDD_HHMMSS.log (locale-independent timestamp)
REM "--channel <name>" as the first arguments tags the log, so channels do not mix.
set "TAG="
if /i "%~1"=="--channel" set "TAG=_%~2"

for /f "tokens=1 delims=." %%t in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "STAMP=%%t"
set "LOG=%LOG_DIR%\pipeline%TAG%_%STAMP%.log"

cd /d "%PIPELINE_ROOT%"
echo [%DATE% %TIME%] run_video_pipeline.py %* > "%LOG%"
"%PYTHON%" run_video_pipeline.py %* >> "%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
echo [%DATE% %TIME%] exit code %RC% >> "%LOG%"

REM Keep a pointer to the latest run for quick inspection.
copy /y "%LOG%" "%LOG_DIR%\pipeline%TAG%_latest.log" > nul

exit /b %RC%
