$ErrorActionPreference = 'SilentlyContinue'
function Section($t) { Write-Output ""; Write-Output ("=" * 60); Write-Output "## $t"; Write-Output ("=" * 60) }

Section "1. Installed printers"
Get-Printer | Select-Object Name, DriverName, PortName, PrinterStatus | Format-Table -AutoSize | Out-String -Width 200

Section "2. Printer ports"
Get-PrinterPort | Select-Object Name, Description, PrinterHostAddress | Format-Table -AutoSize | Out-String -Width 200

Section "3. SERIALCOMM registry"
$rk = 'HKLM:\HARDWARE\DEVICEMAP\SERIALCOMM'
if (Test-Path $rk) {
  (Get-ItemProperty $rk).PSObject.Properties |
    Where-Object { $_.Name -notlike 'PS*' } |
    ForEach-Object { "  {0,-30} -> {1}" -f $_.Name, $_.Value }
} else { "  (no SERIALCOMM key)" }

Section "4. .NET serial ports"
[System.IO.Ports.SerialPort]::GetPortNames() | ForEach-Object { "  $_" }

Section "5. Win32_SerialPort"
Get-CimInstance Win32_SerialPort | Select-Object DeviceID, Description, PNPDeviceID | Format-Table -AutoSize | Out-String -Width 200

Section "6. Bluetooth devices"
Get-PnpDevice -Class Bluetooth | Select-Object Status, FriendlyName, InstanceId | Format-Table -AutoSize | Out-String -Width 250

Section "7. Ports class devices"
Get-PnpDevice -Class Ports | Select-Object Status, FriendlyName, InstanceId | Format-Table -AutoSize | Out-String -Width 250

Section "8. Suspected printer USB devices"
Get-PnpDevice | Where-Object { $_.FriendlyName -match 'print|thermal|POS|receipt|N80|D40' } |
  Select-Object Status, Class, FriendlyName, InstanceId | Format-Table -AutoSize | Out-String -Width 250

Section "9. Bluetooth/Ports with keyword"
Get-PnpDevice | Where-Object { $_.FriendlyName -match 'BT|BLE|SPP|Printer|POS' -and $_.Class -match 'Bluetooth|Ports|USB' } |
  Select-Object Status, Class, FriendlyName | Format-Table -AutoSize | Out-String -Width 250

Section "10. Printer drivers"
Get-PrinterDriver | Select-Object Name | Format-Table -AutoSize | Out-String -Width 200

Section "11. Python env"
$pycmd = (Get-Command python).Source
"  python: $pycmd"
& python --version 2>&1 | ForEach-Object { "  $_" }
& python -c "import win32print; print('  pywin32: OK')" 2>&1 | ForEach-Object { "  $_" }
& python -c "import serial; print('  pyserial: OK')" 2>&1 | ForEach-Object { "  $_" }
& python -c "import win32com.client; print('  pywin32 com: OK')" 2>&1 | ForEach-Object { "  $_" }

Section "12. Bluetooth services"
Get-Service bthserv, BTAGService, BthAvctpSvc, bthhfsrv | Select-Object Name, Status, StartType | Format-Table -AutoSize | Out-String -Width 120

Section "13. OS info"
"  " + (Get-CimInstance Win32_OperatingSystem).Caption
"  build: " + (Get-CimInstance Win32_OperatingSystem).BuildNumber
"  arch : " + $env:PROCESSOR_ARCHITECTURE
"  admin: " + ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
