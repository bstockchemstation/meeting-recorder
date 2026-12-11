# Force-closes the Meeting Recorder tray app and any transcription it started.
$procs = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
    Where-Object { $_.CommandLine -like '*meeting-recorder*' }
if ($procs) {
    foreach ($p in $procs) {
        Stop-Process -Id $p.ProcessId -Force
        Write-Host "Stopped process $($p.ProcessId)"
    }
} else {
    Write-Host "Meeting Recorder is not running."
}
Write-Host ""
Write-Host "If a dot is still in the tray, move the mouse over it and it will disappear."
