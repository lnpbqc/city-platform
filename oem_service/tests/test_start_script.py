import base64
import os
from pathlib import Path
import shutil
import subprocess

import pytest


def test_windows_powershell_reads_startup_messages_as_utf8():
    powershell = shutil.which('powershell.exe')
    if os.name != 'nt' or powershell is None:
        pytest.skip('Windows PowerShell is required for this encoding regression')
    script = Path(__file__).resolve().parents[1] / 'start.ps1'
    command = r'''
$tokens = $null; $errors = $null
$path = $env:OEM_TEST_START_SCRIPT
$actual = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
$expected = [scriptblock]::Create([IO.File]::ReadAllText($path, [Text.Encoding]::UTF8)).Ast
$predicate = {
    param($node)
    $node -is [System.Management.Automation.Language.StringConstantExpressionAst] -or
    $node -is [System.Management.Automation.Language.ExpandableStringExpressionAst]
}
$actualMessages = @($actual.FindAll($predicate, $true) | ForEach-Object { $_.Value }) -join [char]0
$expectedMessages = @($expected.FindAll($predicate, $true) | ForEach-Object { $_.Value }) -join [char]0
if ($errors.Count -gt 0 -or $actualMessages -cne $expectedMessages) {
    Write-Output 'Windows PowerShell decoded startup messages incorrectly'
    exit 1
}
'''
    encoded = base64.b64encode(command.encode('utf-16-le')).decode('ascii')
    result = subprocess.run(
        [powershell, '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
        env={**os.environ, 'OEM_TEST_START_SCRIPT': str(script)},
        capture_output=True, timeout=15,
    )
    assert result.returncode == 0, result.stdout.decode('ascii', errors='replace')
