$ErrorActionPreference = "Stop"
$TaskName = "HousingMonitor_Anass"
$Dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonW = "C:\Users\MSI\AppData\Local\hermes\hermes-agent\venv\Scripts\pythonw.exe"
if (-not (Test-Path $PythonW)) { $PythonW = (Get-Command pythonw.exe).Source }
$Script = Join-Path $Dir "housing_monitor.py"

$Action = New-ScheduledTaskAction -Execute $PythonW -Argument "`"$Script`"" -WorkingDirectory $Dir
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 2)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Zero-token Grenoble/Isere multi-site housing monitor" -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Output "Task '$TaskName' registered and started silently in the background."
