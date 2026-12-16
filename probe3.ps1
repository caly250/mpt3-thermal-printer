$ErrorActionPreference='SilentlyContinue'
function S($t){Write-Output "";Write-Output ("="*62);Write-Output "## $t";Write-Output ("="*62)}
$MAC='6632A0FC793A'

S "1. PnP entries matching printer MAC"
Get-PnpDevice | Where-Object { $_.InstanceId -like "*$MAC*" } |
  Select-Object Status,Class,FriendlyName,InstanceId | Format-Table -AutoSize | Out-String -Width 220

S "2. All BTHLE (BLE) device entries"
Get-PnpDevice | Where-Object { $_.InstanceId -like 'BTHLE\*' } |
  Select-Object Status,FriendlyName,InstanceId | Format-Table -AutoSize | Out-String -Width 220

S "3. PnP properties of the printer device"
$ids = (Get-PnpDevice | Where-Object { $_.InstanceId -like "*$MAC*" }).InstanceId
foreach($i in $ids){
  "  --- $i"
  Get-PnpDeviceProperty -InstanceId $i |
    Where-Object { $_.KeyName -match 'FriendlyName|DeviceDesc|ProblemCode|ConfigFlags|IsPaired|Address|EnumeratorName|DevNodeStatus|ContainerId' } |
    ForEach-Object { "      {0,-52} = {1}" -f ($_.KeyName -replace 'DEVPKEY_',''), ($_.Data -join ',') }
}
if(-not $ids){ "  (no PnP entry found for this MAC)" }

S "4. Registry: BTHPORT (classic stack) device key"
$k="HKLM:\SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters\Devices\6632a0fc793a"
if(Test-Path $k){ Get-ItemProperty $k | Select-Object * -ExcludeProperty PS* | Format-List | Out-String -Width 160 } else { "  (absent)" }

S "5. BLE enum / pairing stores"
foreach($p in @('HKLM:\SYSTEM\CurrentControlSet\Services\BTHLEEnum','HKLM:\SYSTEM\CurrentControlSet\Services\BTHLEDevice','HKLM:\SYSTEM\CurrentControlSet\Enum\BTHLE')) {
  if(Test-Path $p){ "  EXISTS  $p" } else { "  absent  $p" }
}
"  --- Enum\BTHLE children:"
Get-ChildItem 'HKLM:\SYSTEM\CurrentControlSet\Enum\BTHLE' -ErrorAction SilentlyContinue | ForEach-Object { "      " + $_.PSChildName }

S "6. Bluetooth adapter power management (selective suspend can kill BLE)"
Get-CimInstance -Namespace root\wmi -ClassName MSPower_DeviceEnable |
  Select-Object InstanceName,Enable | Format-Table -AutoSize | Out-String -Width 220

S "7. Serial / SPP ports"
Get-CimInstance Win32_SerialPort | Select-Object DeviceID,Description | Format-Table -AutoSize | Out-String -Width 140

S "8. Any PnP device named MPT"
Get-PnpDevice | Where-Object { $_.FriendlyName -match 'MPT' } |
  Select-Object Status,Class,FriendlyName,InstanceId | Format-Table -AutoSize | Out-String -Width 220

S "9. Bluetooth-related services"
Get-Service | Where-Object { $_.Name -match '^bth|Bluetooth|BTAG' } |
  Select-Object Name,Status,StartType | Format-Table -AutoSize | Out-String -Width 120
