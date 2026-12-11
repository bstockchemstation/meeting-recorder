# Meeting Recorder - one-time setup for Windows.
# Run by double-clicking Setup.bat (it calls this script).
param([switch]$AddToStartup)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

# 1. Find a supported Python (3.10 - 3.13)
Step "Looking for Python 3.12 / 3.11 / 3.13"
$pyVer = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    foreach ($v in "3.12", "3.11", "3.13", "3.10") {
        & py "-$v" -c "import sys" 2>$null
        if ($LASTEXITCODE -eq 0) { $pyVer = $v; break }
    }
}
if (-not $pyVer) {
    Write-Host "No supported Python found. Installing Python 3.12 for your user account..."
    winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
    Write-Host "`nPython installed. Close this window and run Setup.bat again." -ForegroundColor Yellow
    exit 0
}
Write-Host "Using Python $pyVer"

# 2. Virtual environment (keeps everything inside this folder)
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Step "Creating virtual environment"
    & py "-$pyVer" -m venv .venv
}
$vpy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $vpy -m pip install --upgrade pip --quiet

# 3. PyTorch: GPU build if an NVIDIA card is present, otherwise CPU build
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    Step "NVIDIA graphics card found - installing GPU version of PyTorch (large download)"
    $index = "https://download.pytorch.org/whl/cu128"
} else {
    Step "No NVIDIA graphics card - installing CPU version of PyTorch"
    $index = "https://download.pytorch.org/whl/cpu"
}
& $vpy -m pip install "torch~=2.8.0" "torchaudio~=2.8.0" "torchvision~=0.23.0" --index-url $index
if ($LASTEXITCODE -ne 0) { throw "PyTorch install failed" }

# 4. WhisperX + recorder dependencies
Step "Installing WhisperX and recorder packages"
& $vpy -m pip install "whisperx==3.8.6" sounddevice soundfile pystray pillow
if ($LASTEXITCODE -ne 0) { throw "Package install failed" }

# 5. Check
Step "Checking the install"
& $vpy -c "import torch, whisperx, sounddevice, pystray; print('OK. GPU acceleration:', 'yes' if torch.cuda.is_available() else 'no (CPU)')"
& $vpy recorder.py --list-devices

# 6. Optional: start the tray app when Windows starts
if ($AddToStartup) {
    Step "Adding Meeting Recorder to Windows startup"
    $startup = [Environment]::GetFolderPath("Startup")
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut((Join-Path $startup "Meeting Recorder.lnk"))
    $lnk.TargetPath = Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe"
    $lnk.Arguments = "`"$(Join-Path $PSScriptRoot 'recorder.py')`""
    $lnk.WorkingDirectory = $PSScriptRoot
    $lnk.Save()
}

Write-Host "`nSetup complete." -ForegroundColor Green
Write-Host "Next: put your Hugging Face token in config.json (see README.md), then double-click 'Start Meeting Recorder.bat'."
