<#
Run from PowerShell:
  .\scripts\test_challenges.ps1                 # all challenges + regressions
  .\scripts\test_challenges.ps1 -Challenge 11   # just durable refunds
No operational order records are regenerated, deleted, or modified by this script.
#>
param(
    [ValidateRange(0, 15)]
    [int]$Challenge = 0
)
$ErrorActionPreference = 'Stop'
$repoPath = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $repoPath
$previousMockMode = $env:DESK_MOCK_LLM
try {
    $env:DESK_MOCK_LLM = '1'
    if ($Challenge -eq 0) {
        python -m unittest discover -s tests -v
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } else {
        $challengeNumber = '{0:D2}' -f $Challenge
        $pattern = "test_ch${challengeNumber}_*.py"
        python -m unittest discover -s tests -p $pattern -v
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
} finally {
    if ($null -eq $previousMockMode) {
        Remove-Item Env:DESK_MOCK_LLM -ErrorAction SilentlyContinue
    } else {
        $env:DESK_MOCK_LLM = $previousMockMode
    }
    Pop-Location
}
