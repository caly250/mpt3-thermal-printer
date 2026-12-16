$ErrorActionPreference = 'SilentlyContinue'
function Section($t) { Write-Output ""; Write-Output ("=" * 60); Write-Output "## $t"; Write-Output ("=" * 60) }

Section "A. Am I in Administrators group? (elevation possible?)"
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
"  user: " + $id.Name
$isAdmin = ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
"  elevated now : $isAdmin"
$grp = ($id.Groups | ForEach-Object { try { $_.Translate([Security.Principal.NTAccount]).Value } catch {} }) -match 'Administrators|Administrateurs'
"  in Admins grp: " + [bool]$grp

Section "B. Inbox Generic/Text Only driver INF present?"
foreach ($f in @('prnms001.inf','prnms002.inf','prnms003.inf','prnms009.inf','prnms011.inf')) {
  $p = "C:\Windows\INF\$f"
  "  {0,-16} {1}" -f $f, (Test-Path $p)
}
"  DriverStore prnms001:"
Get-ChildItem "C:\Windows\System32\DriverStore\FileRepository" -Directory -Filter "prnms001*" | ForEach-Object { "    " + $_.Name }

Section "C. All printer-class drivers known to spooler"
Get-PrinterDriver | Select-Object Name, PrinterEnvironment | Format-Table -AutoSize | Out-String -Width 160

Section "D. Bluetooth device details for SPP-bound devices"
Get-PnpDevice -Class Ports | ForEach-Object {
  "  --- " + $_.FriendlyName
  "      InstanceId: " + $_.InstanceId
  $d = Get-PnpDeviceProperty -InstanceId $_.InstanceId -ErrorAction SilentlyContinue
  foreach ($k in @('DEVPKEY_Device_FriendlyName','DEVPKEY_Device_DeviceDesc','DEVPKEY_Device_BusReportedDeviceDesc','DEVPKEY_Bluetooth_DeviceAddress')) {
    $v = $d | Where-Object { $_.KeyName -eq $k }
    if ($v) { "      {0} = {1}" -f $k, ($v.Data -join ',') }
  }
}

Section "E. Paired Bluetooth devices (from registry, with COD)"
$bt = 'HKLM:\SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters\Devices'
if (Test-Path $bt) {
  Get-ChildItem $bt | ForEach-Object {
    $mac = $_.PSChildName
    $name = (Get-ItemProperty $_.PSPath).Name
    $nm = ''
    if ($name) { $nm = [Text.Encoding]::UTF8.GetString($name) -replace "`0",'' }
    "  {0}  {1}" -f $mac, $nm
  }
}

Section "F. Bluetooth local radio + SPP service enabled?"
Get-Service -Name 'BTAGService','bthserv','BthAvctpSvc','BthHFSrv','BluetoothUserService*' |
  Select-Object Name, Status, StartType | Format-Table -AutoSize | Out-String -Width 120

Section "G. Spooler status"
Get-Service Spooler | Select-Object Name, Status, StartType | Format-Table -AutoSize | Out-String -Width 100

Section "H. Is COM3 / COM4 currently 'connected' (BT link up)?"
Add-Type -AssemblyName System.IO.Ports -ErrorAction SilentlyContinue
foreach ($p in @('COM3','COM4')) {
  try {
    $sp = New-Object System.IO.Ports.SerialPort $p
    $sp.ReadTimeout = 500; $sp.WriteTimeout = 500
    $sp.Open()
    "  {0}: OPEN OK  (link alive)" -f $p
    $sp.Close()
  } catch {
    "  {0}: cannot open -> {1}" -f $p, $_.Exception.Message
  }
}

Section "I. Existing printer shares / WMI printer list"
Get-CimInstance Win32_Printer | Select-Object Name, PortName, DriverName, Shared, Network | Format-Table -AutoSize | Out-String -Width 160
