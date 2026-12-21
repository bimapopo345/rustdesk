# Throwaway #17757 reproduction on Windows: the official 1.5.5 exe is installed as the
# host (service, console session); the Flutter controller from each revision runs in
# flutter test with a copy of the same release's librustdesk.dll. Run from flutter\.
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

$p = Start-Process -FilePath "$env:RUNNER_TEMP\pkg\rustdesk.exe" -ArgumentList '--silent-install' -PassThru
if (-not $p.WaitForExit(240000)) { Write-Output 'silent install still running after 240 s' }
$deadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $deadline -and -not (Get-NetTCPConnection -LocalPort 21118 -State Listen -ErrorAction SilentlyContinue)) { Start-Sleep 3 }
if (-not (Get-NetTCPConnection -LocalPort 21118 -State Listen -ErrorAction SilentlyContinue)) { throw 'RustDesk is not listening on 21118' }
Get-CimInstance Win32_Process -Filter "Name='rustdesk.exe'" | ForEach-Object { "pid $($_.ProcessId) session $($_.SessionId): $($_.CommandLine)" }
$inst = 'C:\Program Files\RustDesk'
New-Item -ItemType Directory -Force C:\ctl | Out-Null
Copy-Item "$inst\*" C:\ctl -Recurse -Force
$env:PATH = "C:\ctl;$env:PATH"
$env:TRANSFER_LIB = 'C:\ctl\librustdesk.dll'

$fx = 'C:\fx'
$env:REPRO_ROOT = $fx
New-Item -ItemType Directory -Force "$fx\d\proj" | Out-Null
1..20 | ForEach-Object { Set-Content -Path ("$fx\d\proj\f{0:D2}.txt" -f $_) -Value "file $_" }
$lock = "$fx\d\proj\.locked.dat"
Set-Content $lock 'locked'
attrib +h $lock
$cmd = "`$f = [IO.File]::Open('$lock', 'Open', 'ReadWrite', 'None'); Start-Sleep 7200"
Start-Process powershell -ArgumentList '-NoProfile', '-Command', $cmd -WindowStyle Hidden | Out-Null
Start-Sleep 3
$locked = $false
try { [IO.File]::OpenRead($lock).Close() } catch [IO.IOException] { $locked = $true }
Write-Output "fixture: 20 files + hidden .locked.dat (attributes $((Get-Item $lock -Force).Attributes)), held open by another process: $locked"
$ntuser = Get-Item "$env:USERPROFILE\NTUSER.DAT" -Force -ErrorAction SilentlyContinue
if ($ntuser) { Write-Output "runner profile NTUSER.DAT attributes: $($ntuser.Attributes)" }
$appdata = Get-Item "$env:USERPROFILE\AppData" -Force -ErrorAction SilentlyContinue
if ($appdata) { Write-Output "runner profile AppData attributes: $($appdata.Attributes)" }

$ErrorActionPreference = 'Continue'
$counts = "$env:RUNNER_TEMP\counts"
"Windows Server 2022 | Official 1.5.5 Windows peer (installed service) | Direct loopback" | Set-Content $counts
foreach ($t in @(@{ n = 'master'; r = 'e71a2b0b3' }, @{ n = 'pr'; r = '8219927ea' })) {
    cmd /c "git show $($t.r):flutter/lib/models/file_model.dart > lib\models\file_model.dart"
    if ($LASTEXITCODE -ne 0) { throw "git show $($t.r) failed" }
    $env:TRANSFER_BUILD = $t.n
    $env:REPRO_SCENARIOS = 'locked'
    "$($t.n) $($t.r)" | Add-Content $counts
    $log = "$env:RUNNER_TEMP\$($t.n).log"
    flutter test --no-pub -r expanded --timeout 300s test\repro_17757_test.dart 2>&1 | Tee-Object -FilePath $log
    Select-String -Path $log -Pattern '^RESULT ' | ForEach-Object { $_.Line } | Add-Content $counts
}
Get-Content $counts
