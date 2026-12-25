#Requires -Version 5.1
<#
.SYNOPSIS
    Per-user installer for WorkBuddy Token Cost (Windows 10/11, no admin required).

.DESCRIPTION
    Copies the packaged executables into a per-user directory, creates Start Menu
    and Desktop shortcuts, and registers an entry in "Apps & features".
    The installer is intentionally idempotent: running it again upgrades in place.

.PARAMETER SourceDir
    Directory containing WorkBuddyTokenCost.exe and WorkBuddyTokenCost_CLI.exe.
    Defaults to the script directory, then ..\dist, then ..

.PARAMETER InstallDir
    Target directory. Defaults to %LOCALAPPDATA%\Programs\WorkBuddyTokenCost.

.PARAMETER AddToPath
    Append the install directory to the current user's PATH (new terminals only).

.PARAMETER NoShortcuts
    Do not create Desktop or Start Menu shortcuts (portable / CI use).

.PARAMETER Silent
    Do not prompt. Running instances are closed automatically.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Silent -AddToPath
#>
[CmdletBinding()]
param(
    [string]$SourceDir = "",
    [string]$InstallDir = "",
    [switch]$AddToPath,
    [switch]$NoShortcuts,
    [switch]$Silent
)

$ErrorActionPreference = "Stop"

$AppId = "WorkBuddyTokenCost"
$AppName = "WorkBuddy Token Cost"
$Publisher = "Aojiaojiejie"
$GuiExe = "WorkBuddyTokenCost.exe"
$CliExe = "WorkBuddyTokenCost_CLI.exe"
$UninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$AppId"

function Write-Step {
    param([string]$Message)
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Fail {
    param([string]$Message)
    Write-Host "[ERROR] $Message" -ForegroundColor Red
    exit 1
}

function Stop-RunningApp {
    foreach ($name in @($AppId, "${AppId}_CLI")) {
        $procs = Get-Process -Name $name -ErrorAction SilentlyContinue
        if ($procs) {
            $procs | Stop-Process -Force -ErrorAction SilentlyContinue
            foreach ($p in $procs) {
                try { $p | Wait-Process -Timeout 10 -ErrorAction SilentlyContinue } catch { }
            }
            Start-Sleep -Milliseconds 300
        }
    }
}

function Copy-WithRetry {
    param([string]$Source, [string]$Destination)
    for ($i = 0; $i -lt 8; $i++) {
        try {
            Copy-Item -LiteralPath $Source -Destination $Destination -Force -ErrorAction Stop
            return
        }
        catch {
            if ($i -eq 7) { throw }
            Start-Sleep -Milliseconds 400
        }
    }
}

function Test-ProtectedPath {
    param([string]$Dir)
    if (-not $Dir) { return $true }
    $trimmedInput = $Dir.Trim()
    if ($trimmedInput -match '^[A-Za-z]:\\?$') { return $true }
    try { $full = [System.IO.Path]::GetFullPath($Dir) } catch { return $true }
    $trim = $full.TrimEnd('\')
    $root = [System.IO.Path]::GetPathRoot($full).TrimEnd('\')
    if (-not $trim -or -not $root) { return $true }
    if ($trim -ieq $root) { return $true }
    $protected = @(
        $env:SystemRoot,
        $env:ProgramFiles,
        ${env:ProgramFiles(x86)},
        $env:LOCALAPPDATA,
        $env:APPDATA,
        $env:USERPROFILE
    )
    foreach ($path in $protected) {
        if ($path) {
            $pf = [System.IO.Path]::GetFullPath($path).TrimEnd('\')
            if ($trim -ieq $pf) { return $true }
        }
    }
    return $false
}

# ---------------------------------------------------------------- locate payload
if (-not $SourceDir) {
    $candidates = @(
        $PSScriptRoot,
        (Join-Path $PSScriptRoot "..\dist"),
        (Join-Path $PSScriptRoot "..")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path (Join-Path $candidate $GuiExe)) {
            $SourceDir = (Resolve-Path -LiteralPath $candidate).Path
            break
        }
    }
}

if (-not $SourceDir -or -not (Test-Path (Join-Path $SourceDir $GuiExe))) {
    Fail "Cannot find $GuiExe. Build it first (build.ps1) or pass -SourceDir <folder>."
}
$SourceDir = (Resolve-Path -LiteralPath $SourceDir).Path

$guiPath = Join-Path $SourceDir $GuiExe
$cliPath = Join-Path $SourceDir $CliExe
if (-not (Test-Path $cliPath)) {
    Fail "Cannot find $CliExe next to $GuiExe."
}

# ---------------------------------------------------------------- verify checksums
$sumFile = Join-Path $SourceDir "SHA256SUMS.txt"
if (-not (Test-Path -LiteralPath $sumFile)) {
    Fail "SHA256SUMS.txt not found next to the executables. Refusing to install unverified files."
}
Write-Step "Verifying SHA256 checksums"
$sums = @{}
foreach ($line in Get-Content -LiteralPath $sumFile) {
    $trimmed = $line.Trim()
    if (-not $trimmed) { continue }
    if ($trimmed -match '^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$') {
        $sums[$matches[2]] = $matches[1].ToUpperInvariant()
    }
    else {
        Fail "Malformed line in SHA256SUMS.txt: $trimmed"
    }
}
foreach ($required in @($GuiExe, $CliExe)) {
    if (-not $sums.ContainsKey($required)) {
        Fail "SHA256SUMS.txt does not contain an entry for $required. Refusing to install."
    }
    $file = Join-Path $SourceDir $required
    if (-not (Test-Path -LiteralPath $file)) {
        Fail "Missing payload file: $file"
    }
    $actual = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToUpperInvariant()
    if ($actual -ne $sums[$required]) {
        Fail "Checksum mismatch for $required. Refusing to install."
    }
}
foreach ($name in $sums.Keys) {
    if ($name -in @($GuiExe, $CliExe)) { continue }
    $file = Join-Path $SourceDir $name
    if (Test-Path -LiteralPath $file) {
        $actual = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToUpperInvariant()
        if ($actual -ne $sums[$name]) {
            Fail "Checksum mismatch for $name. Refusing to install."
        }
    }
}

# ---------------------------------------------------------------- resolve target
if (-not $InstallDir) {
    $InstallDir = Join-Path $env:LOCALAPPDATA "Programs\$AppId"
}
if (Test-ProtectedPath $InstallDir) {
    Fail "Refusing to install into a protected directory: $InstallDir"
}
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir).TrimEnd('\')

# Only allow: a new/empty directory, an existing install with our marker, or a same-named
# directory that already contains our exe (migration). Never turn an arbitrary existing
# directory (e.g. %LOCALAPPDATA%\Programs) into an uninstall deletion target.
if (Test-Path -LiteralPath $InstallDir) {
    if (-not (Test-Path -LiteralPath $InstallDir -PathType Container)) {
        Fail "InstallDir exists and is not a directory: $InstallDir"
    }
    $hasMarker = Test-Path -LiteralPath (Join-Path $InstallDir ".workbuddy-token-cost")
    $hasOurExe = (Test-Path -LiteralPath (Join-Path $InstallDir $GuiExe)) -or (Test-Path -LiteralPath (Join-Path $InstallDir $CliExe))
    $leaf = Split-Path $InstallDir -Leaf
    $entries = @(Get-ChildItem -LiteralPath $InstallDir -Force -ErrorAction SilentlyContinue)
    if ($entries.Count -gt 0 -and -not $hasMarker) {
        if (-not ($hasOurExe -and ($leaf -ieq $AppId))) {
            Fail "Refusing to install into a non-empty directory not owned by ${AppName} - $InstallDir"
        }
    }
}

# ---------------------------------------------------------------- version
$productVersion = (Get-Item -LiteralPath $guiPath).VersionInfo.ProductVersion
if (-not $productVersion) {
    Fail "Cannot determine ProductVersion from $GuiExe."
}
if ($productVersion -match '^(\d+\.\d+\.\d+)\.0$') {
    $displayVersion = $matches[1]
}
else {
    $displayVersion = $productVersion
}

Write-Step "Installing $AppName $displayVersion"
Write-Host "    From : $SourceDir"
Write-Host "    To   : $InstallDir"

# ---------------------------------------------------------------- running instances
$running = @()
foreach ($name in @($AppId, "${AppId}_CLI")) {
    $running += @(Get-Process -Name $name -ErrorAction SilentlyContinue)
}
if ($running.Count -gt 0) {
    if ($Silent) {
        Write-Host "    Closing running instances..." -ForegroundColor Yellow
        Stop-RunningApp
    } else {
        $answer = Read-Host "WorkBuddy Token Cost is running. Close it and continue? [y/N]"
        if ($answer -notmatch '^(y|yes)$') {
            Fail "Aborted by user."
        }
        Stop-RunningApp
    }
}

# ---------------------------------------------------------------- copy files
New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
Copy-WithRetry -Source $guiPath -Destination (Join-Path $InstallDir $GuiExe)
Copy-WithRetry -Source $cliPath -Destination (Join-Path $InstallDir $CliExe)

foreach ($scriptName in @("install.ps1", "uninstall.ps1")) {
    $scriptPath = Join-Path $PSScriptRoot $scriptName
    if (Test-Path $scriptPath) {
        Copy-WithRetry -Source $scriptPath -Destination (Join-Path $InstallDir $scriptName)
    }
}

$licensePath = Join-Path $SourceDir "LICENSE"
if (Test-Path $licensePath) {
    Copy-WithRetry -Source $licensePath -Destination (Join-Path $InstallDir "LICENSE")
}
else {
    Write-Host "    [WARN] LICENSE not found in payload; MIT redistribution requires it." -ForegroundColor Yellow
}

# Marker used by the uninstaller to prove the directory belongs to this app.
Set-Content -LiteralPath (Join-Path $InstallDir ".workbuddy-token-cost") -Value $displayVersion -Encoding ASCII

# ---------------------------------------------------------------- shortcuts
if (-not $NoShortcuts) {
    Write-Step "Creating shortcuts"
    $shell = New-Object -ComObject WScript.Shell
    $desktop = [Environment]::GetFolderPath("Desktop")
    $programs = [Environment]::GetFolderPath("Programs")
    $startDir = Join-Path $programs $AppId
    New-Item -ItemType Directory -Path $startDir -Force | Out-Null

    $links = @(
        @{ Path = (Join-Path $desktop "$AppName.lnk"); Target = (Join-Path $InstallDir $GuiExe); Args = ""; Desc = "WorkBuddy Token Cost dashboard" },
        @{ Path = (Join-Path $startDir "$AppName.lnk"); Target = (Join-Path $InstallDir $GuiExe); Args = ""; Desc = "WorkBuddy Token Cost dashboard" },
        @{ Path = (Join-Path $startDir "WorkBuddy Token Cost (CLI).lnk"); Target = (Join-Path $InstallDir $CliExe); Args = "--watch"; Desc = "WorkBuddy Token Cost live CLI" }
    )

    foreach ($link in $links) {
        $shortcut = $shell.CreateShortcut($link.Path)
        $shortcut.TargetPath = $link.Target
        $shortcut.Arguments = $link.Args
        $shortcut.WorkingDirectory = $InstallDir
        $shortcut.IconLocation = "$(Join-Path $InstallDir $GuiExe),0"
        $shortcut.Description = $link.Desc
        $shortcut.Save()
    }
}

# ---------------------------------------------------------------- PATH (optional)
if ($AddToPath) {
    Write-Step "Updating user PATH"
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $userPath) { $userPath = "" }
    $entries = @($userPath.Split(';') | Where-Object { $_ -ne "" })
    $already = $false
    foreach ($entry in $entries) {
        if ($entry.TrimEnd('\') -ieq $InstallDir) { $already = $true }
    }
    if (-not $already) {
        $newPath = (@($entries) + $InstallDir) -join ';'
        [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
        Write-Host "    Added to PATH (open a new terminal to use it)."
    }
    else {
        Write-Host "    Already present in PATH."
    }
}

# ---------------------------------------------------------------- Apps & features entry
Write-Step "Registering uninstall entry"
New-Item -Path $UninstallKey -Force | Out-Null

$uninstallCmd = "`"$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe`" -NoProfile -ExecutionPolicy Bypass -File `"$InstallDir\uninstall.ps1`""
$quietUninstallCmd = "$uninstallCmd -Silent"

$bytes = (Get-ChildItem -LiteralPath $InstallDir -Recurse -File | Measure-Object -Property Length -Sum).Sum
$sizeKb = [int]($bytes / 1KB)

New-ItemProperty -Path $UninstallKey -Name "DisplayName" -Value $AppName -PropertyType String -Force | Out-Null
New-ItemProperty -Path $UninstallKey -Name "DisplayVersion" -Value $displayVersion -PropertyType String -Force | Out-Null
New-ItemProperty -Path $UninstallKey -Name "Publisher" -Value $Publisher -PropertyType String -Force | Out-Null
New-ItemProperty -Path $UninstallKey -Name "InstallLocation" -Value $InstallDir -PropertyType String -Force | Out-Null
New-ItemProperty -Path $UninstallKey -Name "DisplayIcon" -Value "$(Join-Path $InstallDir $GuiExe),0" -PropertyType String -Force | Out-Null
New-ItemProperty -Path $UninstallKey -Name "UninstallString" -Value $uninstallCmd -PropertyType String -Force | Out-Null
New-ItemProperty -Path $UninstallKey -Name "QuietUninstallString" -Value $quietUninstallCmd -PropertyType String -Force | Out-Null
New-ItemProperty -Path $UninstallKey -Name "InstallDate" -Value (Get-Date -Format "yyyyMMdd") -PropertyType String -Force | Out-Null
New-ItemProperty -Path $UninstallKey -Name "EstimatedSize" -Value $sizeKb -PropertyType DWord -Force | Out-Null
New-ItemProperty -Path $UninstallKey -Name "NoModify" -Value 1 -PropertyType DWord -Force | Out-Null
New-ItemProperty -Path $UninstallKey -Name "NoRepair" -Value 1 -PropertyType DWord -Force | Out-Null

Write-Host ""
Write-Host "Installed $AppName $displayVersion" -ForegroundColor Green
Write-Host "  GUI : $(Join-Path $InstallDir $GuiExe)"
Write-Host "  CLI : $(Join-Path $InstallDir $CliExe)"
Write-Host "  Uninstall: Settings > Apps, or run uninstall.ps1 in the install folder."
exit 0
