# Fallback: builds a LatchCrew release on your own Windows machine and creates a DRAFT GitHub release.
# Normally releases run on GitHub with the Release workflow (.github/workflows/release.yml).
#
# It builds a fresh clone of origin/main, so nothing uncommitted in your checkout can reach the installer.
# Needs: git, Python 3.12, Inno Setup 6.6 or later, and the GitHub CLI signed in (gh auth login).
#
#   .\tools\release.ps1             # test, build, then create the draft release
#   .\tools\release.ps1 -DryRun     # test and build only; publishes nothing
#
# The draft is not public until you publish it on the Releases page.
[CmdletBinding()]
param(
    [switch]$DryRun,
    [string]$Python,
    [string]$Compiler,
    [string]$WorkRoot = (Join-Path ([IO.Path]::GetTempPath()) 'latchcrew-release')
)
$ErrorActionPreference = 'Stop'

function Step([string]$text) { Write-Host "==> $text" -ForegroundColor Cyan }

# Runs a program and stops on a non-zero exit. Through cmd so progress written to stderr is not treated as an error.
function Invoke-Checked([string]$what, [string]$command) {
    cmd /c "$command 2>&1"
    if ($LASTEXITCODE) { throw "$what failed (exit $LASTEXITCODE)" }
}

if (-not $Python) {
    $Python = (cmd /c 'py -3.12 -c "import sys; print(sys.executable)" 2>nul')
    if (-not $Python) { $Python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source }
}
if (-not $Python -or (cmd /c "`"$Python`" -c `"import sys; print('%d.%d' % sys.version_info[:2])`"") -ne '3.12') {
    throw 'Python 3.12 is required. Pass -Python <path to python.exe>.'
}
if (-not $Compiler) {
    $Compiler = @("$env:ProgramFiles\Inno Setup 7\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 7\ISCC.exe",
                  "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") |
        Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $Compiler) { throw 'Inno Setup was not found. Pass -Compiler <path to ISCC.exe>.' }
foreach ($tool in 'git', 'gh') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool is not on PATH" }
}

$origin = git -C $PSScriptRoot remote get-url origin
if ($LASTEXITCODE) { throw 'Run this from a checkout of the repository.' }
$source = Join-Path $WorkRoot (Get-Date -Format 'yyyyMMdd-HHmmss')

Step "Cloning main into $source"
Invoke-Checked 'git clone' "git clone --quiet --branch main --single-branch `"$origin`" `"$source`""
Push-Location -LiteralPath $source
try {
    $commit = git rev-parse HEAD
    $version = (cmd /c "`"$Python`" -c `"from app_version import VERSION; print(VERSION)`"")
    if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid app version in app_version.py' }
    $installerVersion = [regex]::Match((Get-Content installer\latchcrew.iss -Raw), '#define AppVersion "([^"]+)"').Groups[1].Value
    if ($installerVersion -ne $version) { throw "installer\latchcrew.iss says $installerVersion, app_version.py says $version" }
    $notesVersion = (cmd /c "`"$Python`" -c `"import whats_new; print(whats_new.CHANGES[0][0])`"")
    if ($notesVersion -ne $version) { throw "whats_new.py has no entry for $version. Cut the version with tools\set_version.py." }
    Step "Releasing $version from $($commit.Substring(0, 7))"

    $repo = gh repo view --json nameWithOwner --jq .nameWithOwner
    if ($LASTEXITCODE) { throw 'gh cannot read the repository. Run gh auth login.' }
    # Drafts have no tag yet, so compare against the release list rather than tags.
    $existing = @(gh release list --repo $repo --limit 100 --json tagName --jq '.[].tagName')
    if ($LASTEXITCODE) { throw 'Could not list releases' }
    if ($existing -contains "v$version") {
        if (-not $DryRun) { throw "A release for v$version already exists. Raise the version first." }
        Write-Warning "A release for v$version already exists; a real run would stop here."
    }

    Step 'Installing the build requirements into a fresh environment'
    Invoke-Checked 'venv' "`"$Python`" -m venv .venv"
    $venv = Join-Path $source '.venv\Scripts\python.exe'
    Invoke-Checked 'pip' "`"$venv`" -m pip install --disable-pip-version-check --quiet -r requirements-build.txt"

    Step 'Tests'
    Invoke-Checked 'Tests' "`"$venv`" -m unittest discover -s tests"

    Step 'Building the onedir and onefile packages'
    Invoke-Checked 'onedir build' "`"$venv`" build_exe.py --mode onedir"
    Invoke-Checked 'onefile build' "`"$venv`" build_exe.py --mode onefile"

    Step 'Packaging checks'
    $env:RUN_FROZEN_PACKAGING = '1'
    try { Invoke-Checked 'Packaging checks' "`"$venv`" -m unittest discover -s tests -p test_frozen_packaging.py" }
    finally { Remove-Item Env:RUN_FROZEN_PACKAGING }

    Step 'Compiling the installer'
    $payload = (Resolve-Path 'dist\v8-onedir\LatchCrew').Path
    & $Compiler /Q "/DPayloadDir=$payload" installer\latchcrew.iss
    if ($LASTEXITCODE) { throw "Inno Setup failed (exit $LASTEXITCODE)" }
    $setup = Get-Item 'dist\setup\LatchCrew-v8-Setup.exe'
    $hash = (Get-FileHash $setup.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $($setup.Name)" | Set-Content "$($setup.FullName).sha256" -Encoding ascii
    Write-Host "Built $($setup.FullName)"
    Write-Host "SHA-256 $hash"

    # The fresh-PC walkthrough for this exact installer (docs\RELEASE-CHECKLIST.md, with the hash filled in).
    $checklist = Join-Path $setup.DirectoryName "LatchCrew-$version-fresh-pc-checklist.md"
    $steps = (Get-Content docs\RELEASE-CHECKLIST.md -Raw)
    "# LatchCrew $version fresh-PC walkthrough`r`n`r`nCommit $commit`r`nInstaller $($setup.Name)`r`nSHA-256 $hash`r`n`r`n$steps" |
        Set-Content $checklist -Encoding utf8
    Write-Host "Fresh-PC checklist: $checklist"

    if ($DryRun) {
        Write-Host 'Dry run: nothing was published.' -ForegroundColor Yellow
        return
    }
    Step "Creating the draft release v$version"
    gh release create "v$version" $setup.FullName "$($setup.FullName).sha256" --repo $repo --draft `
        --target $commit --title "LatchCrew $version" --generate-notes
    if ($LASTEXITCODE) { throw 'Could not create the draft release' }
    Write-Host 'Draft created. Publish it only when the owner asks. The fresh-PC checklist is installation testing; the owner decides whether this release needs it.' -ForegroundColor Green
    Write-Host "Checklist: $checklist" -ForegroundColor Green
} finally {
    Pop-Location
}
