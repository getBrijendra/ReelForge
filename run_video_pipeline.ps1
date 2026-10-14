<#
.SYNOPSIS
Creates a project's narration, background music, diagrams, and final video.

.EXAMPLE
.\run_video_pipeline.ps1 -Project project-day18 -Theme neon

.EXAMPLE
.\run_video_pipeline.ps1 -Project project-day20 -Theme paper `
    -MusicMood excited -MusicTempo 118 -MusicIntensity 0.9 `
    -MusicInstruments 'drums,guitar,bass,pad,flute'

.EXAMPLE
.\run_video_pipeline.ps1 -Project project-day20 -Theme paper -NoBackgroundMusic

The project folder must live inside ReelForge (this script's folder).  Processing stops as soon
as any step returns a non-zero exit code, so a video is never made from stale
or incomplete inputs.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateNotNullOrEmpty()]
    [ValidatePattern('^[^\\/:*?"<>|]+$')]
    [string]$Project,

    [Parameter(Mandatory, Position = 1)]
    [ValidateNotNullOrEmpty()]
    [string]$Theme,

    [string]$Brand = 'बुद्ध लास्टमाइल',
    [string]$Voice = 'Gacrux',
    [string]$Language = 'hi-IN',
    [string]$Instruction = 'Energetic। बुद्ध के संवाद को कोमलता से बोलिए',
    [ValidateRange(0.0, 2.0)]
    [double]$Temperature = 0.7,

    [ValidateSet('auto', 'excited', 'inspiring', 'tense', 'peaceful', 'reflective')]
    [string]$MusicMood = 'auto',
    [ValidateRange(40.0, 180.0)]
    [double]$MusicTempo = 110.0,
    [ValidateRange(0.0, 1.0)]
    [double]$MusicIntensity = 0.85,
    [ValidateNotNullOrEmpty()]
    [string]$MusicInstruments = 'auto',
    [string]$MusicEmotionArc,
    [ValidateRange(0, 2147483647)]
    [int]$MusicSeed = 20,
    [switch]$NoBackgroundMusic
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$pipelineRoot = $PSScriptRoot
$repoRoot = Split-Path -Parent $pipelineRoot
$python = Join-Path $repoRoot '.venv\Scripts\python.exe'

if ($Project -in '.', '..') {
    throw "Project must be a folder inside $pipelineRoot."
}

$projectDir = Join-Path $pipelineRoot $Project
$scriptFile = Join-Path $projectDir 'script.txt'
$audioFile = Join-Path $projectDir 'audio_output.wav'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Python environment not found: $python"
}
if (-not (Test-Path -LiteralPath $projectDir -PathType Container)) {
    throw "Project folder not found: $projectDir"
}
if (-not (Test-Path -LiteralPath $scriptFile -PathType Leaf)) {
    throw "Narration script not found: $scriptFile"
}

function Invoke-PipelineStep {
    param(
        [Parameter(Mandatory)]
        [string]$Name,
        [Parameter(Mandatory)]
        [scriptblock]$Command
    )

    Write-Host "`n==> $Name"
    & $Command
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        throw "$Name failed with exit code $exitCode. Later steps were not run."
    }
}

Push-Location -LiteralPath $pipelineRoot
try {
    Invoke-PipelineStep 'Creating audio' {
        & $python gemini_tts.py -f $scriptFile -v $Voice -l $Language `
            -i $Instruction --temperature $Temperature -o $audioFile
    }
    if (-not $NoBackgroundMusic) {
        Invoke-PipelineStep 'Creating background music' {
            $musicArgs = @(
                'make_background_music.py', $Project,
                '--narration', $audioFile,
                '--mood', $MusicMood,
                '--tempo', $MusicTempo,
                '--intensity', $MusicIntensity,
                '--instruments', $MusicInstruments,
                '--seed', $MusicSeed,
                '--mix'
            )
            if ($MusicEmotionArc) {
                $musicArgs += @('--emotion-arc', $MusicEmotionArc)
            }
            & $python @musicArgs
        }
    }
    Invoke-PipelineStep 'Creating diagrams' {
        & $python make_diagrams.py $Project --theme $Theme --brand $Brand
    }
    Invoke-PipelineStep 'Creating video' {
        $videoArgs = @('make_video.py', $Project, '--motion', '--transition', 'random')
        if ($NoBackgroundMusic) {
            $videoArgs += '--no-background-music'
        }
        & $python @videoArgs
    }
}
finally {
    Pop-Location
}

Write-Host "`nCompleted: $projectDir\video.mp4"
