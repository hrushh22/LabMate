@echo off
setlocal EnableExtensions

rem Always run from the project root, including when this file is double-clicked.
cd /d "%~dp0" || (
    echo [LabMate] ERROR: Could not open the project directory.
    pause
    exit /b 1
)

title LabMate
set "VENV_PYTHON=.venv\Scripts\python.exe"
set "INSTALL_DEPENDENCIES=0"

if not exist "%VENV_PYTHON%" (
    echo [LabMate] Creating the Python virtual environment...
    where py >nul 2>&1
    if not errorlevel 1 (
        py -3 -m venv .venv
    ) else (
        where python >nul 2>&1
        if errorlevel 1 (
            echo [LabMate] ERROR: Python 3 was not found.
            echo Install Python 3 from https://www.python.org/downloads/ and try again.
            goto :startup_failed
        )
        python -m venv .venv
    )
    if errorlevel 1 goto :startup_failed
    set "INSTALL_DEPENDENCIES=1"
)

rem Repair an existing environment if the packages needed at startup are absent.
if "%INSTALL_DEPENDENCIES%"=="0" (
    "%VENV_PYTHON%" -c "import fastapi, uvicorn, pydantic, pydantic_settings, httpx, numpy, dotenv" >nul 2>&1
    if errorlevel 1 set "INSTALL_DEPENDENCIES=1"
)

if "%INSTALL_DEPENDENCIES%"=="1" (
    echo [LabMate] Installing dependencies...
    "%VENV_PYTHON%" -m pip install --upgrade pip --quiet
    if errorlevel 1 goto :startup_failed
    "%VENV_PYTHON%" -m pip install -r requirements.txt --quiet
    if errorlevel 1 goto :startup_failed
)

if not exist ".env" (
    copy /Y ".env.example" ".env" >nul
    if errorlevel 1 goto :startup_failed
    echo [LabMate] Created .env from .env.example.
)

if not exist "app\rag\seed_incidents.json" (
    echo [LabMate] Generating the synthetic RAG dataset...
    "%VENV_PYTHON%" scripts\generate_synthetic_data.py
    if errorlevel 1 goto :startup_failed
)

if not exist "app\rag\faiss_index.npz" goto :build_index
if not exist "app\rag\faiss_index.meta.json" goto :build_index
goto :start_app

:build_index
echo [LabMate] Building the vector index...
"%VENV_PYTHON%" scripts\seed_faiss.py
if errorlevel 1 goto :startup_failed

:start_app
echo.
echo [LabMate] Starting at http://localhost:8000/
echo [LabMate] Press Ctrl+C to stop the server.
echo.
"%VENV_PYTHON%" -m uvicorn app.main:app --reload %*
set "APP_EXIT_CODE=%ERRORLEVEL%"
if not "%APP_EXIT_CODE%"=="0" (
    echo.
    echo [LabMate] The server exited with code %APP_EXIT_CODE%.
    pause
)
endlocal & exit /b %APP_EXIT_CODE%

:startup_failed
echo.
echo [LabMate] Startup failed. Review the error above and try again.
pause
endlocal
exit /b 1
