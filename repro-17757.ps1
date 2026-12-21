# Throwaway #17757 e2e on Windows. The host is installed as a service (it reads files in the
# CM process): first the official 1.5.5 exe, then the PR build over it. The Flutter controller
# of the PR runs in flutter test with either the PR build's librustdesk.dll or 1.5.5's.
# Run from flutter\.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$sysRoot = 'C:\Windows\ServiceProfiles\LocalService\AppData\Roaming\RustDesk'
$env:TRANSFER_PASSWORD = 'Rd' + [guid]::NewGuid().ToString('N').Substring(0, 16)
Write-Output "::add-mask::$env:TRANSFER_PASSWORD"
$utf8 = New-Object System.Text.UTF8Encoding($false)
New-Item -ItemType Directory -Force "$sysRoot\config" | Out-Null
[IO.File]::WriteAllText("$sysRoot\config\RustDesk.toml", "password = '$env:TRANSFER_PASSWORD'`n", $utf8)
[IO.File]::WriteAllText("$sysRoot\config\RustDesk2.toml", @"
[options]
direct-server = 'Y'
custom-rendezvous-server = '127.0.0.1'
verification-method = 'use-permanent-password'
approve-mode = 'password'
"@, $utf8)
New-Item -ItemType Directory -Force "$env:APPDATA\RustDesk\config" | Out-Null
[IO.File]::WriteAllText("$env:APPDATA\RustDesk\config\RustDesk2.toml", "[options]`ncustom-rendezvous-server = '127.0.0.1'`n", $utf8)
$inst = 'C:\Program Files\RustDesk'

function Install-Host($exe, $label) {
    $p = Start-Process -FilePath $exe -ArgumentList '--silent-install' -PassThru
    if (-not $p.WaitForExit(240000)) { Write-Output "silent install of $label still running after 240 s" }
    Start-Sleep 5
    $deadline = (Get-Date).AddSeconds(180)
    while ((Get-Date) -lt $deadline -and -not (Get-NetTCPConnection -LocalPort 21118 -State Listen -ErrorAction SilentlyContinue)) { Start-Sleep 3 }
    if (-not (Get-NetTCPConnection -LocalPort 21118 -State Listen -ErrorAction SilentlyContinue)) { throw "$label is not listening on 21118" }
    Get-CimInstance Win32_Process -Filter "Name='rustdesk.exe'" | ForEach-Object { "pid $($_.ProcessId) session $($_.SessionId): $($_.CommandLine)" }
    "installed $label, librustdesk.dll $((Get-FileHash "$inst\librustdesk.dll").Hash.Substring(0, 16))"
}

$fx = 'C:\fx'
$env:REPRO_ROOT = $fx
$holders = @()
foreach ($d in @('d', 'u')) {
    New-Item -ItemType Directory -Force "$fx\$d\proj" | Out-Null
    1..20 | ForEach-Object { Set-Content -Path ("$fx\$d\proj\f{0:D2}.txt" -f $_) -Value "file $_" }
    $lock = "$fx\$d\proj\.locked.dat"
    Set-Content $lock 'locked'
    attrib +h $lock
    $cmd = "`$f = [IO.File]::Open('$lock', 'Open', 'ReadWrite', 'None'); Start-Sleep 7200"
    $holders += Start-Process powershell -ArgumentList '-NoProfile', '-Command', $cmd -WindowStyle Hidden -PassThru
}
Start-Sleep 3
foreach ($d in @('d', 'u')) {
    $lock = "$fx\$d\proj\.locked.dat"
    $locked = $false
    try { [IO.File]::OpenRead($lock).Close() } catch [IO.IOException] { $locked = $true }
    Write-Output "fixture ${d}: 20 files + hidden .locked.dat ($((Get-Item $lock -Force).Attributes)), held open by another process: $locked"
}

New-Item -ItemType Directory -Force C:\ctlpr | Out-Null
Copy-Item "$env:RUNNER_TEMP\prbuild\*" C:\ctlpr -Recurse -Force
$path0 = $env:PATH
$counts = "$env:RUNNER_TEMP\counts"
"Windows Server 2022 | host installed as a service | direct loopback | PR $env:PR_SHA" | Set-Content $counts

# The receiver must not touch a file the controller left out: neither promote a stale
# .download over it nor change its time.
function Seed-UploadTarget($name) {
    $dst = "$fx\updest-$name-upload-locked\proj"
    New-Item -ItemType Directory -Force $dst | Out-Null
    [IO.File]::WriteAllText("$dst\.locked.dat", 'original')
    [IO.File]::WriteAllText("$dst\.locked.dat.download", 'stale')
    (Get-Item -LiteralPath "$dst\.locked.dat").LastWriteTime = [datetime]'2001-01-01'
}
function Check-UploadTarget($name) {
    $dst = "$fx\updest-$name-upload-locked\proj"
    $f = Get-Item -LiteralPath "$dst\.locked.dat" -Force
    "check ${name}: f*.txt=$((Get-ChildItem -LiteralPath $dst -Filter 'f*.txt').Count) " +
        ".locked.dat='$([IO.File]::ReadAllText("$dst\.locked.dat"))' mtime=$($f.LastWriteTime.ToString('yyyy-MM-dd')) " +
        ".download kept=$(Test-Path -LiteralPath "$dst\.locked.dat.download")" | Add-Content $counts
}

function Run-Phase($name, $libDir, $scenarios) {
    $ErrorActionPreference = 'Continue'
    $env:PATH = "$libDir;$path0"
    $env:TRANSFER_LIB = "$libDir\librustdesk.dll"
    $env:TRANSFER_BUILD = $name
    $env:REPRO_SCENARIOS = $scenarios
    "$name (lib $((Get-FileHash $env:TRANSFER_LIB).Hash.Substring(0, 16)))" | Add-Content $counts
    $log = "$env:RUNNER_TEMP\$name.log"
    flutter test --no-pub -r expanded --timeout 300s test\repro_17757_test.dart 2>&1 | Tee-Object -FilePath $log
    Select-String -Path $log -Pattern '^RESULT |^Connected to ' | ForEach-Object { $_.Line } | Add-Content $counts
    $ErrorActionPreference = 'Stop'
}

Install-Host "$env:RUNNER_TEMP\pkg\rustdesk.exe" 'official 1.5.5' | Add-Content $counts
New-Item -ItemType Directory -Force C:\ctl155 | Out-Null
Copy-Item "$inst\*" C:\ctl155 -Recurse -Force
Seed-UploadTarget 'host155-ctlpr'
Run-Phase 'host155-ctlpr' 'C:\ctlpr' 'locked,upload-locked'
Check-UploadTarget 'host155-ctlpr'

Install-Host "$env:RUNNER_TEMP\prbuild\rustdesk.exe" 'PR build' | Add-Content $counts
if ((Get-FileHash "$inst\librustdesk.dll").Hash -ne (Get-FileHash 'C:\ctlpr\librustdesk.dll').Hash) { throw 'the PR build did not replace 1.5.5' }
Seed-UploadTarget 'hostpr-ctlpr'
Run-Phase 'hostpr-ctlpr' 'C:\ctlpr' 'locked,upload-locked'
Check-UploadTarget 'hostpr-ctlpr'
Run-Phase 'hostpr-ctl155' 'C:\ctl155' 'locked'

$holders | ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
Get-Content $counts
