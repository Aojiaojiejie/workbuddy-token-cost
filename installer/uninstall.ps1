#Requires -Version 5.1
<#
.SYNOPSIS
    Per-user uninstaller for WorkBuddy Token Cost.

.DESCRIPTION
    Removes the installed files, shortcuts, optional PATH entry, and the
    "Apps & features" registration. Refuses to delete directories that do not
    carry the installer marker, so a mistyped path cannot wipe unrelated data.

.PARAMETER InstallDir
    Override the recorded install directory (normally read from the registry).

.PARAMETER Silent
    Do not prompt for confirmation.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\uninstall.ps1

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\uninstall.ps1 -Silent
#>
[CmdletBinding()]
param(
    [string]$InstallDir = "",
    [switch]$Silent
)

$ErrorActionPreference = "Stop"

$AppId = "WorkBuddyTokenCost"
$AppName = "WorkBuddy Token Cost"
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

function Remove-OwnedShortcut {
    param([string]$LinkPath)
    if (-not (Test-Path -LiteralPath $LinkPath)) { return }
    try {
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($LinkPath)
        $target = [System.IO.Path]::GetFullPath($shortcut.TargetPath).TrimEnd('\')
    }
    catch {
        return
    }
    $prefix = $InstallDir.TrimEnd('\') + '\'
    if ($target.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $LinkPath -Force -ErrorAction SilentlyContinue
    }
}

# ---------------------------------------------------------------- resolve install dir
if (-not $InstallDir) {
    if (Test-Path $UninstallKey) {
        $recorded = (Get-ItemProperty -Path $UninstallKey -Name "InstallLocation" -ErrorAction SilentlyContinue).InstallLocation
        if ($recorded) { $InstallDir = $recorded }
    }
}
if (-not $InstallDir) {
    $InstallDir = Join-Path $env:LOCALAPPDATA "Programs\$AppId"
}
if (Test-ProtectedPath $InstallDir) {
    Fail "Refusing to remove a protected directory: $InstallDir"
}
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir).TrimEnd('\')

$marker = Join-Path $InstallDir ".workbuddy-token-cost"
$hasMarker = Test-Path -LiteralPath $marker
$hasExe = (Test-Path -LiteralPath (Join-Path $InstallDir "WorkBuddyTokenCost.exe")) -or (Test-Path -LiteralPath (Join-Path $InstallDir "WorkBuddyTokenCost_CLI.exe"))
# Marker is authoritative; without it, require both our folder name and our exe
# so a mistyped -InstallDir can never wipe an unrelated directory.
$looksLikeOurs = $hasMarker -or (((Split-Path $InstallDir -Leaf) -ieq $AppId) -and $hasExe)
if (-not $looksLikeOurs) {
    Fail "Refusing to remove '$InstallDir': no installer marker or expected executable found."
}

Write-Step "Uninstalling $AppName"
Write-Host "    Directory: $InstallDir"

if (-not $Silent) {
    $answer = Read-Host "Remove $AppName and all shortcuts? [y/N]"
    if ($answer -notmatch '^(y|yes)$') {
        Write-Host "Cancelled."
        exit 0
    }
}

# ---------------------------------------------------------------- stop processes
Stop-RunningApp

# ---------------------------------------------------------------- shortcuts
Write-Step "Removing shortcuts"
$desktopLink = Join-Path ([Environment]::GetFolderPath("Desktop")) "$AppName.lnk"
Remove-OwnedShortcut -LinkPath $desktopLink

$startDir = Join-Path ([Environment]::GetFolderPath("Programs")) $AppId
foreach ($linkName in @("$AppName.lnk", "WorkBuddy Token Cost (CLI).lnk")) {
    Remove-OwnedShortcut -LinkPath (Join-Path $startDir $linkName)
}
if (Test-Path -LiteralPath $startDir) {
    $left = @(Get-ChildItem -LiteralPath $startDir -Force -ErrorAction SilentlyContinue)
    if ($left.Count -eq 0) {
        Remove-Item -LiteralPath $startDir -Force -ErrorAction SilentlyContinue
    }
}

# ---------------------------------------------------------------- PATH entry
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($userPath) {
    $entries = @($userPath.Split(';') | Where-Object { $_ -ne "" -and ($_.TrimEnd('\') -ine $InstallDir) })
    $newPath = $entries -join ';'
    if ($newPath -ne $userPath) {
        Write-Step "Removing PATH entry"
        [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    }
}

# ---------------------------------------------------------------- registry
Write-Step "Removing Apps & features entry"
Remove-Item -LiteralPath $UninstallKey -Recurse -Force -ErrorAction SilentlyContinue

# ---------------------------------------------------------------- files
# Remove only the known files written by this installer; keep the directory if other
# files remain inside instead of recursively wiping it.
if (Test-Path -LiteralPath $InstallDir) {
    Write-Step "Removing files"
    Set-Location $env:TEMP
    foreach ($name in @("WorkBuddyTokenCost.exe", "WorkBuddyTokenCost_CLI.exe",
                        "install.ps1", "uninstall.ps1", "LICENSE",
                        ".workbuddy-token-cost")) {
        $path = Join-Path $InstallDir $name
        if (Test-Path -LiteralPath $path) {
            Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
        }
    }
    $left = @(Get-ChildItem -LiteralPath $InstallDir -Force -ErrorAction SilentlyContinue)
    if ($left.Count -eq 0) {
        Remove-Item -LiteralPath $InstallDir -Force -ErrorAction SilentlyContinue
    }
    else {
        Write-Host "    Kept $InstallDir (contains other files)" -ForegroundColor Yellow
    }
}
else {
    Write-Host "    Directory already absent."
}

$logPath = Join-Path $env:TEMP "WorkBuddyTokenCost_gui_error.log"
Remove-Item -LiteralPath $logPath -Force -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "Uninstalled $AppName." -ForegroundColor Green
exit 0
