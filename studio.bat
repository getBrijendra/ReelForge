@echo off
REM Opens Video Studio (studio\app.py) in the browser at http://localhost:8501,
REM using the repo's .venv. Local only: it listens on localhost, nowhere else.
REM Extra arguments go to streamlit, e.g.  studio.bat --server.port 8600

setlocal
set "PIPELINE_ROOT=%~dp0"
set "PYTHON=%PIPELINE_ROOT%.venv\Scripts\python.exe"

if not exist "%PYTHON%" (
    echo Python environment not found: %PYTHON%
    exit /b 1
)

cd /d "%PIPELINE_ROOT%"
"%PYTHON%" -m streamlit run studio\app.py --server.address localhost --browser.gatherUsageStats false --client.toolbarMode minimal %*
