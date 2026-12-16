$ErrorActionPreference='Continue'
$d      = "$PSScriptRoot"
$spool  = Join-Path $d "spool"
$prn    = "MPT-III Thermal"
$imgPath= Join-Path $d "_ext_report.png"
$portFile = Join-Path $spool "job.pdf"

Write-Output "=================================================================="
Write-Output "  SIMULATE EXTERNAL APP PRINTING"
Write-Output "=================================================================="

# clear spool
Get-ChildItem $spool -File -ErrorAction SilentlyContinue | Remove-Item -Force
Write-Output "spool cleared"

if (-not (Test-Path $imgPath)) {
  Write-Output "[FAIL] report image missing: $imgPath"
  exit 1
}
Write-Output ("report image: " + (Get-Item $imgPath).Length + " bytes")

Add-Type -AssemblyName System.Drawing
$img = [System.Drawing.Image]::FromFile($imgPath)

$doc = New-Object System.Drawing.Printing.PrintDocument
$doc.PrinterSettings.PrinterName = $prn
$doc.DocumentName = "ExternalAppReport"
$doc.OriginAtMargins = $false
$ps = New-Object System.Drawing.Printing.PaperSize("Receipt80", 315, 1600)
$doc.DefaultPageSettings.PaperSize = $ps

$handler = {
  param($sender, $e)
  $e.Graphics.DrawImage($img, 0, 0, $img.Width, $img.Height)
  $e.HasMorePages = $false
}
$doc.add_PrintPage($handler)

try {
  $doc.Print()
  Write-Output ("[OK] job submitted to '" + $prn + "'")
} catch {
  Write-Output ("[FAIL] " + $_.Exception.Message)
}
$doc.Dispose()

# wait for port file
Write-Output ""
Write-Output "waiting for spool file..."
$found = $false
for ($i=1; $i -le 30; $i++) {
  Start-Sleep -Milliseconds 500
  $f = Get-Item $portFile -ErrorAction SilentlyContinue
  if ($f -and $f.Length -gt 0) {
    Write-Output ("[YES] spool file: " + $f.Length + " bytes (try #" + $i + ")")
    $found = $true
    break
  }
}
if (-not $found) { Write-Output "[NO ] spool file never appeared" }

Write-Output ""
Write-Output "spool contents:"
Get-ChildItem $spool -File -ErrorAction SilentlyContinue |
  Select-Object Name, Length | Format-Table -AutoSize | Out-String -Width 120 | Write-Output
$img.Dispose()
