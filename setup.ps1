param(
    [ValidateSet("cpu", "cu121")]
    [string]$TorchChannel = "cpu",
    [switch]$WithDubbing
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

# $ErrorActionPreference does not cover programs, so check their exit codes.
function Invoke-Checked {
    $Exe, $Rest = $args
    & $Exe @Rest
    if ($LASTEXITCODE -ne 0) {
        throw "Setup stopped because this step did not finish (exit code $LASTEXITCODE): $Exe $Rest"
    }
}

# Coqui TTS and torch 2.5.1 only ship wheels up to Python 3.11, and Pocket TTS needs 3.10 or newer.
function Test-CompatiblePython([string]$Exe) {
    & $Exe -c "import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] < (3, 12) else 1)"
    return $LASTEXITCODE -eq 0
}

function Find-CompatiblePython {
    $Candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        # List what the launcher knows; "py -3.11" itself fails loudly when 3.11 is absent.
        $Candidates += & py -0p | ForEach-Object { if ($_ -match '3\.(9|10|11)\b.*?([A-Za-z]:\\.+)$') { $Matches[2] } }
    }
    $OnPath = Get-Command python -ErrorAction SilentlyContinue
    if ($OnPath) { $Candidates += $OnPath.Source }
    # A fresh winget install is not on PATH yet.
    $Candidates += "$env:LocalAppData\Programs\Python\Python311\python.exe"
    $Candidates += "$env:ProgramFiles\Python311\python.exe"
    foreach ($Candidate in $Candidates) {
        if ((Test-Path $Candidate) -and (Test-CompatiblePython $Candidate)) { return $Candidate }
    }
    throw "Python 3.11 was not found. Install Python 3.11 from python.org and rerun this script."
}

Push-Location $Root
try {
    if (-not (Test-Path ".venv")) {
        Invoke-Checked (Find-CompatiblePython) -m venv .venv
    }

    $VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
    $PiperVoiceDir = Join-Path $Root "voices\piper"

    if (-not (Test-CompatiblePython $VenvPython)) {
        throw "The existing .venv uses a Python version this app cannot run on. Rename or remove the .venv folder, then rerun this script."
    }

    Invoke-Checked $VenvPython -m pip install --upgrade pip setuptools wheel

    Invoke-Checked $VenvPython -m pip install torch==2.5.1 torchvision==0.20.1 torchaudio==2.5.1 --index-url "https://download.pytorch.org/whl/$TorchChannel"
    Invoke-Checked $VenvPython -m pip install -r requirements.txt
    if ($WithDubbing) {
        Invoke-Checked $VenvPython -m pip install -r requirements-dubbing.txt
        Write-Host "Dubbing extras installed (transcription, translation, spellcheck)."
        Write-Host "Music separation sets itself up the first time you dub with `"Keep original music`"."
    }
    New-Item -ItemType Directory -Force -Path $PiperVoiceDir | Out-Null
    Invoke-Checked $VenvPython -m piper.download_voices hu_HU-anna-medium en_US-lessac-medium en_GB-alan-medium --download-dir $PiperVoiceDir

    Write-Host ""
    Write-Host "Setup complete."
    Write-Host "Installed Piper voices: hu_HU-anna-medium, en_US-lessac-medium, en_GB-alan-medium"
    Write-Host "Run the app with: .\run.ps1"

    try {
        $StartMenuDir = [Environment]::GetFolderPath("Programs")
        $ShortcutPath = Join-Path $StartMenuDir "Local TTS Generator.lnk"
        $WshShell = New-Object -ComObject WScript.Shell
        $Shortcut = $WshShell.CreateShortcut($ShortcutPath)
        $Shortcut.TargetPath = "powershell.exe"
        $Shortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$Root\run.ps1`""
        $Shortcut.WorkingDirectory = $Root
        $Shortcut.Description = "Local TTS MP3 GUI — generate MP3/OGG/WAV from text"
        $Shortcut.Save()
        Write-Host "Start Menu shortcut created: $ShortcutPath"
    }
    catch {
        Write-Warning "Could not create Start Menu shortcut: $_"
    }
}
finally {
    Pop-Location
}
