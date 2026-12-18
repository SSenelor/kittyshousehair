# Run once in an Administrator PowerShell. Creates the two scheduled tasks.
$root = "C:\kittys_house"
schtasks /Create /TN "KittysHouse Scheduled Jobs" /TR "$root\deploy\windows\run_scheduled.bat" /SC MINUTE /MO 5 /RU SYSTEM /F
schtasks /Create /TN "KittysHouse Nightly Backup"  /TR "$root\deploy\windows\backup.bat"        /SC DAILY /ST 02:30 /RU SYSTEM /F
Write-Host "Tasks created. Check them in Task Scheduler."
