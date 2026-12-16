$TaskName = "HousingMonitor_Anass"
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "Task '$TaskName' stopped and removed."
} else {
    Write-Output "Task '$TaskName' was not registered."
}
