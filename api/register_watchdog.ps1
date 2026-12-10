# Registers the "OrlinForecastAPI" scheduled task that starts serve_forever.ps1
# (the API watchdog) at logon, for the current user. Safe to re-run: it
# replaces the existing task. Run once from PowerShell:
#     powershell -ExecutionPolicy Bypass -File D:\Demand_Forecasting\api\register_watchdog.ps1
# Remove with: Unregister-ScheduledTask -TaskName OrlinForecastAPI -Confirm:$false

$script = Join-Path $PSScriptRoot 'serve_forever.ps1'

$action  = New-ScheduledTaskAction -Execute 'powershell.exe' `
             -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`"" `
             -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
             -ExecutionTimeLimit ([TimeSpan]::Zero) `
             -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
             -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName 'OrlinForecastAPI' -Action $action -Trigger $trigger `
    -Settings $settings -Description 'Keeps the Orlin SKU Production Plan API (run.py) running.' -Force |
    Select-Object TaskName, State
