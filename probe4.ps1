$ErrorActionPreference='SilentlyContinue'
function S($t){Write-Output "";Write-Output ("="*64);Write-Output "## $t";Write-Output ("="*64)}

S "1. Admin status"
$id=[Security.Principal.WindowsIdentity]::GetCurrent()
"  user         : " + $id.Name
"  IsAdminRole  : " + ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
"  --- SID S-1-5-32-544 (Administrators) membership:"
$g = whoami /groups 2>&1 | Select-String 'S-1-5-32-544'
if($g){ $g | ForEach-Object { "    " + $_.Line.Trim() } } else { "    (NOT a member)" }
"  --- net session (admin-only op):"
$ns = net session 2>&1 | Select-Object -First 2
$ns | ForEach-Object { "    " + $_ }

S "2. Printer PORT creation capability test"
$testPort = "DSH_CAP_TEST"
try {
  Add-PrinterPort -Name $testPort -ErrorAction Stop
  "  [YES] Add-PrinterPort SUCCEEDED -> we CAN create ports"
  Remove-PrinterPort -Name $testPort -ErrorAction SilentlyContinue
  "        (test port removed)"
} catch {
  "  [NO ] Add-PrinterPort FAILED: " + $_.Exception.Message
}

S "3. Printer creation capability test"
$testPrn = "DSH_CAP_TEST_PRINTER"
try {
  Add-Printer -Name $testPrn -DriverName "Microsoft Print To PDF" -PortName "PORTPROMPT:" -ErrorAction Stop
  "  [YES] Add-Printer SUCCEEDED"
  Remove-Printer -Name $testPrn -ErrorAction SilentlyContinue
  "        (test printer removed)"
} catch {
  "  [NO ] Add-Printer FAILED: " + $_.Exception.Message
}

S "4. Print driver packages in DriverStore"
Get-ChildItem "C:\Windows\System32\DriverStore\FileRepository" -Directory |
  Where-Object { $_.Name -match '^prn' } | ForEach-Object { "  " + $_.Name }
"  --- INF files:"
foreach($f in @('prnms001.inf','prnms002.inf','prnms003.inf','prnms009.inf','prnms011.inf','prnms012.inf')){
  "    {0,-16} {1}" -f $f, (Test-Path "C:\Windows\INF\$f")
}

S "5. Existing printers"
Get-Printer | Select-Object Name,DriverName,PortName | Format-Table -AutoSize | Out-String -Width 200

S "6. Adobe PDF printer config (auto-save folder?)"
foreach($p in @(
  'HKCU:\Software\Adobe\Acrobat Distiller\PrinterJobControl',
  'HKLM:\SOFTWARE\Adobe\Acrobat Distiller\PrinterJobControl',
  'HKLM:\SOFTWARE\WOW6432Node\Adobe\Acrobat Distiller\PrinterJobControl'
)){
  if(Test-Path $p){
    "  --- $p"
    $o = Get-ItemProperty $p | Select-Object * -ExcludeProperty PS*
    $o.PSObject.Properties | ForEach-Object { "      {0,-28} = {1}" -f $_.Name, ($_.Value -join ',') }
  } else { "  (absent) $p" }
}
"  --- Adobe registry roots:"
foreach($r in @('HKCU:\Software\Adobe','HKLM:\SOFTWARE\Adobe','HKLM:\SOFTWARE\WOW6432Node\Adobe')){
  if(Test-Path $r){ "      $r"; Get-ChildItem $r | Select-Object -First 14 | ForEach-Object { "          " + $_.PSChildName } }
}

S "7. Microsoft Print To PDF settings"
$k='HKLM:\SYSTEM\CurrentControlSet\Control\Print\Printers\Microsoft Print to PDF'
if(Test-Path $k){
  Get-ItemProperty $k | Select-Object * -ExcludeProperty PS* |
    ForEach-Object { $_.PSObject.Properties | ForEach-Object { "    {0,-24} = {1}" -f $_.Name, ($_.Value -join ',') } }
} else { "  (absent)" }

S "8. External rasterizer tools"
foreach($t in @('gswin64c','gswin32c','gs','pdftoppm','pdftocairo','magick','convert','ffmpeg','mutool','sumatrapdf')){
  $c = Get-Command $t -ErrorAction SilentlyContinue
  if($c){ "  [OK]   $t  -> $($c.Source)" } else { "  [MISS] $t" }
}

S "9. Python libs"
$py="python.exe"
& $py -c "import importlib
for m in ['fitz','pypdfium2','pdf2image','PIL','numpy','watchdog','qrcode','cv2','reportlab']:
    try:
        importlib.import_module(m); print('  [OK]  ',m)
    except Exception:
        print('  [MISS]',m)" 2>&1 | ForEach-Object { $_ }

S "10. Spool folder writability"
$sp = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Print\Printers' -Name DefaultSpoolDirectory).DefaultSpoolDirectory
if(-not $sp){ $sp = "C:\Windows\System32\spool\PRINTERS" }
"  spool = $sp"
try {
  $t = Join-Path $sp "dsh_write_test.tmp"
  New-Item -Path $t -ItemType File -Force -ErrorAction Stop | Out-Null
  Remove-Item $t -Force
  "  [YES] writable"
} catch {
  "  [NO ] " + $_.Exception.Message
}

S "11. Print Spooler + RPC"
Get-Service Spooler, RpcSs | Select-Object Name,Status,StartType | Format-Table -AutoSize | Out-String -Width 100

S "12. User profile / Documents path (for watch folder)"
"  USERPROFILE = " + $env:USERPROFILE
"  Documents   = " + [Environment]::GetFolderPath('MyDocuments')
"  Desktop     = " + [Environment]::GetFolderPath('Desktop')
