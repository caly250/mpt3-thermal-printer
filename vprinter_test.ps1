$ErrorActionPreference='Continue'
$spool    = "$PSScriptRoot\spool"
$portName = Join-Path $spool "job.pdf"
$prnName  = "MPT-III Thermal"

Write-Output "=================================================================="
Write-Output "  VIRTUAL PRINTER FEASIBILITY TEST"
Write-Output "=================================================================="

# 1. spool dir
if (-not (Test-Path $spool)) { New-Item -ItemType Directory -Path $spool -Force | Out-Null }
Write-Output "1. spool dir : $spool"
Get-ChildItem $spool -File -ErrorAction SilentlyContinue | ForEach-Object { "   (leftover) " + $_.Name }

# 2. create port (port name IS the file path)
Write-Output "2. create port: $portName"
if (Get-PrinterPort -Name $portName -ErrorAction SilentlyContinue) {
  Write-Output "   already exists, skip"
} else {
  try {
    Add-PrinterPort -Name $portName -ErrorAction Stop
    Write-Output "   [OK] port created"
  } catch {
    Write-Output ("   [FAIL] " + $_.Exception.Message)
  }
}

# 3. create printer
Write-Output "3. create printer: $prnName"
if (Get-Printer -Name $prnName -ErrorAction SilentlyContinue) {
  Write-Output "   already exists"
} else {
  try {
    Add-Printer -Name $prnName -DriverName "Microsoft Print To PDF" -PortName $portName -ErrorAction Stop
    Write-Output "   [OK] printer created"
  } catch {
    Write-Output ("   [FAIL] " + $_.Exception.Message)
  }
}

# 4. status
Write-Output "4. status:"
Get-Printer -Name $prnName -ErrorAction SilentlyContinue |
  Select-Object Name,DriverName,PortName,PrinterStatus | Format-List | Out-String -Width 160 | Write-Output

# 5. real print test
Write-Output "5. sending test job..."
Add-Type -AssemblyName System.Drawing
$doc = New-Object System.Drawing.Printing.PrintDocument
$doc.PrinterSettings.PrinterName = $prnName
$doc.DocumentName = "dsh_capability_test"
$doc.add_PrintPage({
  param($sender, $e)
  $f1 = New-Object System.Drawing.Font("Arial", 28)
  $f2 = New-Object System.Drawing.Font("Arial", 16)
  $e.Graphics.DrawString("MPT-III VIRTUAL PRINTER TEST", $f1, [System.Drawing.Brushes]::Black, 40, 80)
  $e.Graphics.DrawString((Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $f2, [System.Drawing.Brushes]::Black, 40, 160)
})
try {
  $doc.Print()
  Write-Output "   [OK] job submitted"
} catch {
  Write-Output ("   [FAIL] " + $_.Exception.Message)
}
$doc.Dispose()

# 6. wait for file
Write-Output "6. waiting for output file..."
$found = $false
for ($i=1; $i -le 24; $i++) {
  Start-Sleep -Milliseconds 500
  $f = Get-Item $portName -ErrorAction SilentlyContinue
  if ($f -and $f.Length -gt 0) {
    Write-Output ("   [YES] detected on try #$i : " + $f.Name + "  " + $f.Length + " bytes")
    $found = $true
    break
  }
}
if (-not $found) { Write-Output "   [NO ] not found within 12s" }

# 7. dir listing
Write-Output "7. spool dir contents:"
Get-ChildItem $spool -File -ErrorAction SilentlyContinue |
  Select-Object Name, Length, LastWriteTime | Format-Table -AutoSize | Out-String -Width 140 | Write-Output

# 8. queue
Write-Output "8. print queue:"
Get-PrintJob -PrinterName $prnName -ErrorAction SilentlyContinue |
  Select-Object Id,DocumentName,JobStatus,TotalPages | Format-Table -AutoSize | Out-String -Width 140 | Write-Output
Write-Output "   (empty queue = job finished)"

Write-Output ""
Write-Output "=================================================================="
Write-Output "  RESULT"
Write-Output "=================================================================="
if ($found) {
  Write-Output "  [PASS] silent file-port virtual printer WORKS"
  Write-Output "  [PASS] other apps can print to '$prnName' directly"
} else {
  Write-Output "  [FAIL] this approach does not work, need alternative"
}
