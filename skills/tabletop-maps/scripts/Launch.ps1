# Shared by comfy.ps1: runs the skill's Python with arguments that arrive intact.
# (tabletop-maps ships a byte-identical copy beside tabletop.ps1; a test keeps the two equal.)
#
# Why: Windows PowerShell 5.1 builds a native command line from @args without escaping, so embedded quotes,
# empty arguments and trailing backslashes are lost on the way to Python (7.0-7.2 too). So every shell gets a
# command line built here by CommandLineToArgvW's rules, and Python is started through System.Diagnostics.Process
# (one code path for 5.1 and 7).

# One argument as CommandLineToArgvW (and the C runtime) will read it back.
function ConvertTo-WindowsArgument {
    param([AllowEmptyString()][string] $Argument)
    if ($Argument.Length -gt 0 -and $Argument -notmatch '[\s"]') { return $Argument }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    $backslashes = 0
    foreach ($ch in $Argument.ToCharArray()) {
        if ($ch -eq [char]'\') { $backslashes++; continue }
        if ($ch -eq [char]'"') {
            # Backslashes before a quote are doubled, and the quote itself is escaped.
            [void]$sb.Append('\', ($backslashes * 2 + 1)); [void]$sb.Append('"')
        } else {
            [void]$sb.Append('\', $backslashes); [void]$sb.Append($ch)
        }
        $backslashes = 0
    }
    # Trailing backslashes sit before the closing quote, so they are doubled too.
    [void]$sb.Append('\', ($backslashes * 2)); [void]$sb.Append('"')
    return $sb.ToString()
}

function Join-WindowsArguments {
    param([AllowEmptyCollection()][AllowEmptyString()][string[]] $Arguments)
    return (@($Arguments | ForEach-Object { ConvertTo-WindowsArgument $_ }) -join ' ')
}

# A stream read in chunks, so a progress bar's carriage returns can be told from a line end.
function New-LineReader {
    param([Parameter(Mandatory)] $Reader)
    $state = [pscustomobject]@{
        Reader = $Reader; Buffer = (New-Object char[] 4096); Line = (New-Object System.Text.StringBuilder)
        PendingCR = $false; Task = $null
    }
    $state.Task = $Reader.ReadAsync($state.Buffer, 0, $state.Buffer.Length)
    return $state
}

# Whole lines from the chunk that has arrived (none while the read is still pending); starts the next read.
# A line ended by a bare carriage return (a progress bar redrawing itself: "\rframe 1\rframe 2\n") is overwritten
# by what follows, so only the last frame before the next line feed is kept. CR LF is an ordinary line end.
function Read-CompletedLines {
    param([Parameter(Mandatory)] $State)
    $lines = New-Object System.Collections.Generic.List[string]
    if (-not $State.Task -or -not $State.Task.IsCompleted) { return }
    $n = $State.Task.Result
    $cr = [char]13; $lf = [char]10
    for ($i = 0; $i -lt $n; $i++) {
        $c = $State.Buffer[$i]
        if ($State.PendingCR) {
            $State.PendingCR = $false
            if ($c -eq $lf) { $lines.Add($State.Line.ToString()); [void]$State.Line.Clear(); continue }
            [void]$State.Line.Clear()   # a bare CR: what came before is overwritten
        }
        if ($c -eq $cr) { $State.PendingCR = $true }
        elseif ($c -eq $lf) { $lines.Add($State.Line.ToString()); [void]$State.Line.Clear() }
        else { [void]$State.Line.Append($c) }
    }
    if ($n -eq 0) {
        if ($State.Line.Length -gt 0) { $lines.Add($State.Line.ToString()); [void]$State.Line.Clear() }
        $State.Task = $null
    } else {
        $State.Task = $State.Reader.ReadAsync($State.Buffer, 0, $State.Buffer.Length)
    }
    return $lines.ToArray()
}

# Runs `python -I -u <script> <arguments>` (-u: unbuffered, so plain print() lines arrive as they are printed;
# -I ignores PYTHONUNBUFFERED) and leaves its exit code in $script:LartExit (the launcher then does
# `exit $script:LartExit`); nothing is returned, so the output stream carries only Python's stdout.
#   - stdout lines go to the success stream (Write-Output): `$x = & launcher`, `| Tee-Object`, `| Select-String`
#     and `> file` all see them.
#   - stderr lines go to the process's stderr ([Console]::Error), line by line. When a launcher is called in-process
#     (`& comfy.ps1 ...` inside a PowerShell session), `2>&1` does not merge them and `2> file` does not capture
#     them: they go straight to the console. Run it as `powershell.exe -NoProfile -ExecutionPolicy Bypass -File
#     comfy.ps1 ...` and both work (the child's real stderr is redirected). Use that form when logging.
#   - Both are read asynchronously and written as each line arrives, so long jobs still print progress live.
#   - A progress bar that redraws itself with carriage returns (tqdm style) would otherwise flood the output with
#     one line per frame. A line ended by a bare carriage return is overwritten by the next frame, so only the
#     last frame before each line feed is written (a bar therefore shows once, when it finishes its line).
#   - Ctrl-C: the console sends it to every process attached to it, so Python gets it directly. PowerShell then
#     stops this function at its next wake-up (the wait below wakes every 200 ms); the finally block waits for
#     Python to finish its own cleanup and keeps its exit code, so the launcher exits right after Python does.
# Test-only hook: when LART_TEST_MODE=1 AND LART_TEST_SCRIPT is set, that script runs instead of -Script.
# Never set either outside a test.
function Invoke-SkillPython {
    param([Parameter(Mandatory)][string] $Python, [Parameter(Mandatory)][string] $Script,
          [AllowEmptyCollection()][AllowEmptyString()][string[]] $Arguments = @())
    if ($env:LART_TEST_MODE -eq '1' -and $env:LART_TEST_SCRIPT) { $Script = $env:LART_TEST_SCRIPT }
    $script:LartExit = 1
    # Python writes UTF-8 itself (comfy.py / tabletop.py reconfigure their streams); show it the same way here.
    $savedEncoding = $null
    try { $savedEncoding = [Console]::OutputEncoding; [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }
    $p = $null
    try {
        $utf8 = New-Object System.Text.UTF8Encoding $false
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $Python
        $psi.Arguments = Join-WindowsArguments (@('-I', '-u', $Script) + @($Arguments))
        $psi.UseShellExecute = $false
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.StandardOutputEncoding = $utf8
        $psi.StandardErrorEncoding = $utf8
        $psi.WorkingDirectory = (Get-Location -PSProvider FileSystem).ProviderPath
        $p = [System.Diagnostics.Process]::Start($psi)
        $out = New-LineReader $p.StandardOutput
        $err = New-LineReader $p.StandardError
        while ($out.Task -or $err.Task) {
            $pending = [System.Threading.Tasks.Task[]]@(@($out.Task, $err.Task) | Where-Object { $_ })
            [void][System.Threading.Tasks.Task]::WaitAny($pending, 200)
            foreach ($line in @(Read-CompletedLines $out)) { Write-Output $line }
            foreach ($line in @(Read-CompletedLines $err)) { [Console]::Error.WriteLine($line) }
        }
        $p.WaitForExit()
        $script:LartExit = $p.ExitCode
    } finally {
        if ($p -and -not $p.HasExited) { $p.WaitForExit(); $script:LartExit = $p.ExitCode }   # stopped by Ctrl-C: let Python finish
        if ($savedEncoding) { try { [Console]::OutputEncoding = $savedEncoding } catch { } }
    }
}
