# One-time setup for LabMate. Creates .venv and installs requirements.txt.
# Usage:
#   .\run.ps1                     # create/refresh the venv
#   .venv\Scripts\python.exe -m uvicorn app.main:app --reload   # then run the app

$ErrorActionPreference = "Stop"

if (-not (Test-Path ".venv")) {
    Write-Host "Creating virtual environment..."
    python -m venv .venv
}

Write-Host "Installing dependencies..."
& .venv\Scripts\python.exe -m pip install --upgrade pip --quiet
& .venv\Scripts\python.exe -m pip install -r requirements.txt --quiet

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example -- fill in INFERENCE_CLOUD_API_KEY to enable the live LLM."
}

if (-not (Test-Path "app/rag/seed_incidents.json")) {
    Write-Host "Generating synthetic RAG dataset..."
    & .venv\Scripts\python.exe scripts\generate_synthetic_data.py
}

if (-not (Test-Path "app/models/test_success_training.json")) {
    Write-Host "Generating synthetic prediction training records..."
    & .venv\Scripts\python.exe scripts\generate_prediction_training_data.py
}

Write-Host "Training the local logistic-regression prediction model..."
# scikit-learn persistence is version-sensitive, so setup always regenerates
# the artifact for the dependency version installed above.
& .venv\Scripts\python.exe scripts\train_prediction_model.py

Write-Host "Building the vector index..."
& .venv\Scripts\python.exe scripts\seed_faiss.py

Write-Host ""
Write-Host "Setup complete. Next steps:"
Write-Host "  Run the app:      .venv\Scripts\python.exe -m uvicorn app.main:app --reload"
Write-Host "  Run the tests:    .venv\Scripts\python.exe -m pytest -q"
Write-Host "  Run the demo:     .venv\Scripts\python.exe scripts\run_demo_scenario.py"
Write-Host "  Open dashboard:   http://localhost:8000/  (or open web/index.html directly for demo mode)"
