<#
.SYNOPSIS
Registers (or replaces) the "VideoPipeline" Task Scheduler job that runs
run_video_pipeline.bat every day at 20:00 local time (this machine is on IST).

With -Channel the task runs only that channel's database
(run_video_pipeline.bat --channel <name>) and is named VideoPipeline-<name>,
so every channel gets its own task. Give each channel a different -At: they
share the GPU, the browser and the Gemini TTS quota.

.EXAMPLE
.\schedule_video_pipeline.ps1                                      # create/replace the task (CHANNEL_NAME from .env)
.\schedule_video_pipeline.ps1 -Remove                              # delete it
.\schedule_video_pipeline.ps1 -Channel money_lastmile -At 22:30    # task VideoPipeline-money_lastmile
.\schedule_video_pipeline.ps1 -Channel money_lastmile -Remove
#>
[CmdletBinding()]
param(
    [string]$TaskName = 'VideoPipeline',
    [string]$At = '20:00',
    [string]$Channel = '',
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'

if ($Channel -and -not $PSBoundParameters.ContainsKey('TaskName')) {
    $TaskName = "VideoPipeline-$Channel"
}

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed task '$TaskName'."
    return
}

$pipelineRoot = $PSScriptRoot
$bat = Join-Path $pipelineRoot 'run_video_pipeline.bat'
if (-not (Test-Path -LiteralPath $bat -PathType Leaf)) {
    throw "Batch file not found: $bat"
}

$batArgs = if ($Channel) { " --channel $Channel" } else { '' }
$action = New-ScheduledTaskAction -Execute 'cmd.exe' `
    -Argument "/c `"`"$bat`"$batArgs`"" -WorkingDirectory $pipelineRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $At
# StartWhenAvailable: run late if the machine was off/asleep at 20:00.
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -WakeToRun `
    -ExecutionTimeLimit (New-TimeSpan -Hours 6) `
    -MultipleInstances IgnoreNew
# Run as the current user, interactive-only (no stored password needed; the
# task runs when this user is logged on, which is when the GPU/browser stages work).
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal -Force `
    -Description "Runs run_video_pipeline.py$batArgs daily at $At; logs in ReelForge\logs\." | Out-Null

$task = Get-ScheduledTask -TaskName $TaskName
$info = Get-ScheduledTaskInfo -TaskName $TaskName
Write-Host "Registered '$TaskName' (state: $($task.State)); next run: $($info.NextRunTime)"
