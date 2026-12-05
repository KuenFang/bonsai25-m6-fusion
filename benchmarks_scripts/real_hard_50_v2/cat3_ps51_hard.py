"""Category 3 (10 tasks): Real-executed Windows PowerShell 5.1 hardcore tasks.

Every task runs in real `powershell.exe` (Windows PowerShell 5.1) under
`Set-StrictMode -Version Latest` and `$ErrorActionPreference = 'Stop'`, hitting
classic PS 5.1 landmines (single-element array unrolling, no ConvertFrom-Json
-AsHashtable, UTF-8 no-BOM bytes, $1 double-quote regex expansion, .NET Process
stdout/stderr pipe deadlock, CRT argv quoting, SemVer 2.0, INI patching, etc.).
"""

from __future__ import annotations
from typing import Any, Dict, List


def _ps_task(pid: str, origin: str, prompt_body: str, test_ps: str, golden_ps: str) -> Dict[str, Any]:
    return {
        "id": pid,
        "origin": origin,
        "domain": "ps51_hard_exec",
        "type": "ps51_hard_exec",
        "prompt": (
            f"{prompt_body.strip()}\n\n"
            "Requirements:\n"
            "- Must run cleanly in **Windows PowerShell 5.1** under `Set-StrictMode -Version Latest` and `$ErrorActionPreference = 'Stop'`.\n"
            "- ZERO PowerShell 7+ syntax (`??`, `??=`, `&&`, `||`, ternary `? :`, `ConvertFrom-Json -AsHashtable`).\n"
            "- Output ONE clean ```powershell ... ``` code block containing ONLY the function definition(s)."
        ),
        "test_ps": test_ps,
        "golden_response": f"```powershell\n{golden_ps.rstrip()}\n```",
    }


def build_cat3_ps51_hard() -> List[Dict[str, Any]]:
    tasks: List[Dict[str, Any]] = []

    # ── RH21: StrictMode Deep Merge of Nested Hashtables / PSCustomObjects ──
    tasks.append(_ps_task(
        "rh21_ps51_strictmode_deep_merge",
        "ps51-config-merger",
        (
            "Write a Windows PowerShell 5.1 function `Merge-ConfigDeep($Base, $Override)` that converts nested "
            "`[PSCustomObject]` / `[hashtable]` maps into `[hashtable]` and deep-merges `$Override` onto `$Base`:\n"
            "- Nested map + nested map -> recursively merge keys (do NOT mutate inputs).\n"
            "- Arrays/lists in `$Override` REPLACE arrays in `$Base` (never concatenate!), preserving 0-item `@()` and 1-item arrays as arrays (`[object[]]`).\n"
            "- Explicit `$null` value in `$Override` overrides the key to `$null`.\n"
            "- Must not fail under `Set-StrictMode -Version Latest`."
        ),
        golden_ps=(
            "function ConvertTo-PlainMap($Obj) {\n"
            "    if ($null -eq $Obj) { return $null }\n"
            "    if ($Obj -is [System.Collections.IDictionary]) {\n"
            "        $h = @{}\n"
            "        foreach ($k in $Obj.Keys) { $h[$k] = ConvertTo-PlainMap $Obj[$k] }\n"
            "        return $h\n"
            "    }\n"
            "    if ($Obj -is [PSCustomObject]) {\n"
            "        $h = @{}\n"
            "        foreach ($p in $Obj.PSObject.Properties) { $h[$p.Name] = ConvertTo-PlainMap $p.Value }\n"
            "        return $h\n"
            "    }\n"
            "    if (($Obj -is [System.Collections.IEnumerable]) -and -not ($Obj -is [string])) {\n"
            "        $list = New-Object System.Collections.ArrayList\n"
            "        foreach ($el in $Obj) { [void]$list.Add((ConvertTo-PlainMap $el)) }\n"
            "        return ,([object[]]$list.ToArray())\n"
            "    }\n"
            "    return $Obj\n"
            "}\n"
            "function Merge-ConfigDeep($Base, $Override) {\n"
            "    $b = ConvertTo-PlainMap $Base\n"
            "    $o = ConvertTo-PlainMap $Override\n"
            "    if ($null -eq $b) { return $o }\n"
            "    if ($null -eq $o) { return $b }\n"
            "    if (($b -is [hashtable]) -and ($o -is [hashtable])) {\n"
            "        $res = @{}\n"
            "        foreach ($k in $b.Keys) { $res[$k] = $b[$k] }\n"
            "        foreach ($k in $o.Keys) {\n"
            "            $ov = $o[$k]\n"
            "            if ($res.ContainsKey($k) -and ($res[$k] -is [hashtable]) -and ($ov -is [hashtable])) {\n"
            "                $res[$k] = Merge-ConfigDeep $res[$k] $ov\n"
            "            } else {\n"
            "                $res[$k] = $ov\n"
            "            }\n"
            "        }\n"
            "        return $res\n"
            "    }\n"
            "    return $o\n"
            "}\n"
        ),
        test_ps=(
            "$base = ConvertFrom-Json '{\"a\":{\"x\":1,\"y\":2},\"tags\":[\"t1\",\"t2\"],\"keep\":\"ok\",\"drop\":\"old\"}'\n"
            "$over = ConvertFrom-Json '{\"a\":{\"y\":9,\"z\":3},\"tags\":[\"only\"],\"empty\":[],\"drop\":null}'\n"
            "$m = Merge-ConfigDeep $base $over\n"
            "if ($m['a']['x'] -ne 1 -or $m['a']['y'] -ne 9 -or $m['a']['z'] -ne 3) { exit 1 }\n"
            "if ($m['keep'] -ne 'ok' -or $null -ne $m['drop'] -or -not $m.ContainsKey('drop')) { exit 2 }\n"
            "if (-not ($m['tags'] -is [array]) -or $m['tags'].Count -ne 1 -or $m['tags'][0] -ne 'only') { exit 3 }\n"
            "if (-not ($m['empty'] -is [array]) -or $m['empty'].Count -ne 0) { exit 4 }\n"
            "if ($base.a.y -ne 2) { exit 5 }\n"
            "Write-Output 'PS51_EXEC_OK'\n"
        ),
    ))

    # ── RH22: UTF-8 No-BOM JSON Array Preservation (0 / 1 / N items) ──
    tasks.append(_ps_task(
        "rh22_ps51_json_array_utf8_nobom",
        "ps51-json-bom-trap",
        (
            "Write a Windows PowerShell 5.1 function `Update-JsonTagList([string]$Path, [string[]]$Add, [string[]]$Remove)`:\n"
            "- Reads UTF-8 JSON file at `$Path` containing `{\"name\": ..., \"tags\": [...]}`.\n"
            "- Adds elements of `$Add` (deduplicated, preserving order) and removes elements of `$Remove` (exact match).\n"
            "- Writes back valid UTF-8 **WITHOUT BOM** (first 3 bytes MUST NOT be `0xEF 0xBB 0xBF`) preserving CJK characters.\n"
            "- **CRITICAL PS 5.1 Trap**: Even when `tags` ends up with `0` items or `1` item, the JSON output MUST remain a JSON array `[]` or `[\"single\"]` — NEVER `null` and NEVER a bare scalar string!"
        ),
        golden_ps=(
            "function Update-JsonTagList([string]$Path, [string[]]$Add = @(), [string[]]$Remove = @()) {\n"
            "    $raw = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)\n"
            "    $obj = $raw | ConvertFrom-Json\n"
            "    $remSet = New-Object 'System.Collections.Generic.HashSet[string]'\n"
            "    if ($null -ne $Remove) { foreach ($r in $Remove) { [void]$remSet.Add($r) } }\n"
            "    $list = New-Object System.Collections.ArrayList\n"
            "    $seen = New-Object 'System.Collections.Generic.HashSet[string]'\n"
            "    if ($null -ne $obj.tags) {\n"
            "        foreach ($t in @($obj.tags)) {\n"
            "            if (-not $remSet.Contains([string]$t) -and $seen.Add([string]$t)) {\n"
            "                [void]$list.Add([string]$t)\n"
            "            }\n"
            "        }\n"
            "    }\n"
            "    if ($null -ne $Add) {\n"
            "        foreach ($a in $Add) {\n"
            "            if (-not $remSet.Contains([string]$a) -and $seen.Add([string]$a)) {\n"
            "                [void]$list.Add([string]$a)\n"
            "            }\n"
            "        }\n"
            "    }\n"
            "    $outMap = [ordered]@{ name = $obj.name; tags = [object[]]$list.ToArray() }\n"
            "    $json = ConvertTo-Json -InputObject $outMap -Depth 10\n"
            "    $enc = New-Object System.Text.UTF8Encoding($false)\n"
            "    [System.IO.File]::WriteAllText($Path, $json, $enc)\n"
            "}\n"
        ),
        test_ps=(
            "$tf = [System.IO.Path]::GetTempFileName()\n"
            "try {\n"
            "    $enc = New-Object System.Text.UTF8Encoding($false)\n"
            "    [System.IO.File]::WriteAllText($tf, '{\"name\":\"繁體測試\",\"tags\":[\"a\",\"b\"]}', $enc)\n"
            "    Update-JsonTagList -Path $tf -Add @('a') -Remove @('b')\n"
            "    $bytes1 = [System.IO.File]::ReadAllBytes($tf)\n"
            "    if ($bytes1.Length -ge 3 -and $bytes1[0] -eq 0xEF -and $bytes1[1] -eq 0xBB -and $bytes1[2] -eq 0xBF) { exit 1 }\n"
            "    $txt1 = [System.IO.File]::ReadAllText($tf, $enc)\n"
            "    if ($txt1 -notmatch '\"tags\"\\s*:\\s*\\[') { exit 2 }\n"
            "    if ($txt1 -notmatch '繁體測試') { exit 3 }\n"
            "    Update-JsonTagList -Path $tf -Add @() -Remove @('a')\n"
            "    $txt0 = [System.IO.File]::ReadAllText($tf, $enc)\n"
            "    if ($txt0 -notmatch '\"tags\"\\s*:\\s*\\[\\s*\\]') { exit 4 }\n"
            "    Write-Output 'PS51_EXEC_OK'\n"
            "} finally { Remove-Item -LiteralPath $tf -Force -ErrorAction SilentlyContinue }\n"
        ),
    ))

    # ── RH23: Log Redactor Torture (Bearer + Basic + Prefixed ENV + PEM + URL Creds) ──
    tasks.append(_ps_task(
        "rh23_ps51_log_redactor_torture",
        "demovpn-secret-redactor-v2",
        (
            "Write a Windows PowerShell 5.1 function `Protect-LogText([string]$Text)` that redacts ALL of the following "
            "while leaving normal text (like `status=200` and `https://example.com/a`) intact:\n"
            "1. Multi-line PEM private keys `-----BEGIN ... PRIVATE KEY-----...-----END ... PRIVATE KEY-----` -> `<REDACTED_PEM>`\n"
            "2. `Bearer <token>` and `Basic <token>` (case-insensitive) -> `Bearer <REDACTED>` / `Basic <REDACTED>`\n"
            "3. URL credentials `https://user:pass@host/path` -> `https://<REDACTED>@host/path` (for `http://` or `https://`)\n"
            "4. Prefixed secret assignments `([A-Za-z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD))=` followed by either double-quoted `\"...\"`, single-quoted `'...'`, or non-whitespace value -> `<NAME>=<REDACTED>` (remember PS 5.1 single-quote `'$1=<REDACTED>'` so `$1` is NOT expanded!)."
        ),
        golden_ps=(
            "function Protect-LogText([string]$Text) {\n"
            "    if ($null -eq $Text) { return '' }\n"
            "    $out = [regex]::Replace($Text, '-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\\s\\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----', '<REDACTED_PEM>')\n"
            "    $out = [regex]::Replace($out, '(?i)(Bearer|Basic)\\s+[A-Za-z0-9._~+/=-]+', '$1 <REDACTED>')\n"
            "    $out = [regex]::Replace($out, '(?i)(https?://)[^/\\s@]+:[^/\\s@]+@', '$1<REDACTED>@')\n"
            "    $out = [regex]::Replace($out, '(?i)(\\b[A-Za-z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)=)(?:\"[^\"]*\"|''[^'']*''|\\S+)', '$1<REDACTED>')\n"
            "    return $out\n"
            "}\n"
        ),
        test_ps=(
            "$in = @'\n"
            "req Bearer eyJ.abc.def basic dXNlcjpwYXNz url=https://admin:s3cr3t@api.demo.test/v1\n"
            "NVIDIA_API_KEY=\"nvapi-999 secret\" DB_PASSWORD=pw123 status=200 ok=https://public.test/x\n"
            "-----BEGIN EC PRIVATE KEY-----\n"
            "MHcCAQEEIPvtKeyLine1\n"
            "-----END EC PRIVATE KEY-----\n"
            "'@\n"
            "$o = Protect-LogText $in\n"
            "foreach ($leak in @('eyJ.abc.def','dXNlcjpwYXNz','s3cr3t','nvapi-999','pw123','MHcCAQEE')) {\n"
            "    if ($o.Contains($leak)) { exit 1 }\n"
            "}\n"
            "if ($o -notmatch 'Bearer <REDACTED>') { exit 2 }\n"
            "if ($o -notmatch 'basic <REDACTED>') { exit 3 }\n"
            "if ($o -notmatch 'https://<REDACTED>@api\\.demo\\.test/v1') { exit 4 }\n"
            "if ($o -notmatch 'NVIDIA_API_KEY=<REDACTED>') { exit 5 }\n"
            "if ($o -notmatch 'DB_PASSWORD=<REDACTED>') { exit 6 }\n"
            "if ($o -notmatch 'status=200' -or $o -notmatch 'https://public\\.test/x' -or $o -notmatch '<REDACTED_PEM>') { exit 7 }\n"
            "Write-Output 'PS51_EXEC_OK'\n"
        ),
    ))

    # ── RH24: RFC 4180 CSV Parser with Embedded Newlines & Custom Delimiter ──
    tasks.append(_ps_task(
        "rh24_ps51_rfc4180_csv_parser",
        "ps51-csv-rfc4180",
        (
            "Write a pure Windows PowerShell 5.1 function `Parse-Rfc4180Csv([string]$Text, [char]$Delimiter = ',')` "
            "(do NOT rely on `ConvertFrom-Csv`!) that parses RFC 4180 CSV text into `[object[]]` of `[ordered]@{}` rows keyed by header names:\n"
            "- Supports quoted fields containing the delimiter, doubled quotes `\"\"` -> `\"`, AND embedded CRLF/LF newlines inside quotes.\n"
            "- Preserves empty trailing columns (e.g. `a,b,` -> 3rd col `''`).\n"
            "- Always returns an `[object[]]` array (even when 0 or 1 data rows — use unary comma `,`!)."
        ),
        golden_ps=(
            "function Parse-Rfc4180Csv([string]$Text, [char]$Delimiter = ',') {\n"
            "    if ([string]::IsNullOrEmpty($Text)) { return ,@() }\n"
            "    $rows = New-Object System.Collections.ArrayList\n"
            "    $curRow = New-Object System.Collections.ArrayList\n"
            "    $sb = New-Object System.Text.StringBuilder\n"
            "    $inQuote = $false\n"
            "    $i = 0\n"
            "    $n = $Text.Length\n"
            "    while ($i -lt $n) {\n"
            "        $ch = $Text[$i]\n"
            "        if ($inQuote) {\n"
            "            if ($ch -eq '\"') {\n"
            "                if (($i + 1 -lt $n) -and ($Text[$i + 1] -eq '\"')) {\n"
            "                    [void]$sb.Append('\"')\n"
            "                    $i += 2\n"
            "                    continue\n"
            "                } else {\n"
            "                    $inQuote = $false\n"
            "                    $i += 1\n"
            "                    continue\n"
            "                }\n"
            "            } else {\n"
            "                [void]$sb.Append($ch)\n"
            "                $i += 1\n"
            "                continue\n"
            "            }\n"
            "        } else {\n"
            "            if ($ch -eq '\"' -and $sb.Length -eq 0) {\n"
            "                $inQuote = $true\n"
            "                $i += 1\n"
            "                continue\n"
            "            } elseif ($ch -eq $Delimiter) {\n"
            "                [void]$curRow.Add($sb.ToString())\n"
            "                [void]$sb.Clear()\n"
            "                $i += 1\n"
            "                continue\n"
            "            } elseif ($ch -eq \"`r\" -or $ch -eq \"`n\") {\n"
            "                [void]$curRow.Add($sb.ToString())\n"
            "                [void]$sb.Clear()\n"
            "                [void]$rows.Add([string[]]$curRow.ToArray())\n"
            "                $curRow.Clear()\n"
            "                if ($ch -eq \"`r\" -and ($i + 1 -lt $n) -and $Text[$i + 1] -eq \"`n\") { $i += 2 } else { $i += 1 }\n"
            "                continue\n"
            "            } else {\n"
            "                [void]$sb.Append($ch)\n"
            "                $i += 1\n"
            "                continue\n"
            "            }\n"
            "        }\n"
            "    }\n"
            "    if ($sb.Length -gt 0 -or $curRow.Count -gt 0) {\n"
            "        [void]$curRow.Add($sb.ToString())\n"
            "        [void]$rows.Add([string[]]$curRow.ToArray())\n"
            "    }\n"
            "    if ($rows.Count -le 1) { return ,@() }\n"
            "    $headers = $rows[0]\n"
            "    $out = New-Object System.Collections.ArrayList\n"
            "    for ($r = 1; $r -lt $rows.Count; $r++) {\n"
            "        $vals = $rows[$r]\n"
            "        if ($vals.Length -eq 1 -and $vals[0] -eq '' -and $headers.Length -gt 1) { continue }\n"
            "        $rec = [ordered]@{}\n"
            "        for ($c = 0; $c -lt $headers.Length; $c++) {\n"
            "            $v = if ($c -lt $vals.Length) { $vals[$c] } else { '' }\n"
            "            $rec[$headers[$c]] = $v\n"
            "        }\n"
            "        [void]$out.Add($rec)\n"
            "    }\n"
            "    return ,([object[]]$out.ToArray())\n"
            "}\n"
        ),
        test_ps=(
            "$csv = @'\n"
            "id;note;extra\n"
            "1;\"line1\n"
            "\"\"quoted\"\";semi\";\n"
            "'@\n"
            "$res = Parse-Rfc4180Csv -Text $csv -Delimiter ';'\n"
            "if (-not ($res -is [array]) -or $res.Count -ne 1) { exit 1 }\n"
            "if ($res[0]['id'] -ne '1') { exit 2 }\n"
            "$expNote = \"line1`n`\"quoted`\";semi\"\n"
            "if ($res[0]['note'].Replace(\"`r`n\", \"`n\") -ne $expNote) { exit 3 }\n"
            "if ($res[0]['extra'] -ne '') { exit 4 }\n"
            "$empty = Parse-Rfc4180Csv -Text \"a,b`n\"\n"
            "if (-not ($empty -is [array]) -or $empty.Count -ne 0) { exit 5 }\n"
            "Write-Output 'PS51_EXEC_OK'\n"
        ),
    ))

    # ── RH25: Atomic File Swap with SHA-256 Skip, Backup & Validation Rollback ──
    tasks.append(_ps_task(
        "rh25_ps51_atomic_file_swap_rollback",
        "ps51-safe-config-updater",
        (
            "Write a Windows PowerShell 5.1 function `Update-FileAtomic([string]$Path, [string]$Content, [string]$BackupDir, [scriptblock]$Validator = $null)`:\n"
            "- Encodes `$Content` as UTF-8 **without BOM**.\n"
            "- If `$Path` exists and its SHA-256 equals the new content's SHA-256, do NOTHING (create NO backup) and return `[PSCustomObject]@{Changed=$false; BackupPath=$null}`.\n"
            "- Otherwise write new bytes to a temp file in the same directory as `$Path`. If `$Validator` is provided, invoke `& $Validator $tempPath`; if it returns `$false` OR throws, delete the temp file, leave `$Path` completely untouched, create NO backup, and rethrow/throw an error!\n"
            "- If valid: if `$Path` exists, copy it to `$BackupDir` (`<filename>.bak`) creating `$BackupDir` if needed, then atomically replace `$Path` with the temp file, returning `[PSCustomObject]@{Changed=$true; BackupPath=$bakPath}` (or `$null` if file was newly created)."
        ),
        golden_ps=(
            "function Update-FileAtomic([string]$Path, [string]$Content, [string]$BackupDir, [scriptblock]$Validator = $null) {\n"
            "    $enc = New-Object System.Text.UTF8Encoding($false)\n"
            "    $newBytes = $enc.GetBytes($Content)\n"
            "    $sha = [System.Security.Cryptography.SHA256]::Create()\n"
            "    try {\n"
            "        $newHash = [BitConverter]::ToString($sha.ComputeHash($newBytes))\n"
            "        $existed = Test-Path -LiteralPath $Path\n"
            "        if ($existed) {\n"
            "            $oldBytes = [System.IO.File]::ReadAllBytes($Path)\n"
            "            $oldHash = [BitConverter]::ToString($sha.ComputeHash($oldBytes))\n"
            "            if ($oldHash -eq $newHash) {\n"
            "                return [PSCustomObject]@{ Changed = $false; BackupPath = $null }\n"
            "            }\n"
            "        }\n"
            "    } finally {\n"
            "        $sha.Dispose()\n"
            "    }\n"
            "    $dir = Split-Path -Parent $Path\n"
            "    if (-not [string]::IsNullOrEmpty($dir) -and -not (Test-Path -LiteralPath $dir)) {\n"
            "        [void](New-Item -ItemType Directory -Path $dir -Force)\n"
            "    }\n"
            "    $tmp = Join-Path $dir ('.tmp_' + [Guid]::NewGuid().ToString('N'))\n"
            "    [System.IO.File]::WriteAllBytes($tmp, $newBytes)\n"
            "    try {\n"
            "        if ($null -ne $Validator) {\n"
            "            $ok = & $Validator $tmp\n"
            "            if ($ok -eq $false) { throw 'Validation failed' }\n"
            "        }\n"
            "        $bakPath = $null\n"
            "        if ($existed) {\n"
            "            if (-not (Test-Path -LiteralPath $BackupDir)) {\n"
            "                [void](New-Item -ItemType Directory -Path $BackupDir -Force)\n"
            "            }\n"
            "            $bakPath = Join-Path $BackupDir ((Split-Path -Leaf $Path) + '.bak')\n"
            "            Copy-Item -LiteralPath $Path -Destination $bakPath -Force\n"
            "            [System.IO.File]::Replace($tmp, $Path, [System.Management.Automation.Language.NullString]::Value)\n"
            "        } else {\n"
            "            [System.IO.File]::Move($tmp, $Path)\n"
            "        }\n"
            "        return [PSCustomObject]@{ Changed = $true; BackupPath = $bakPath }\n"
            "    } catch {\n"
            "        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }\n"
            "        throw\n"
            "    }\n"
            "}\n"
        ),
        test_ps=(
            "$td = Join-Path ([IO.Path]::GetTempPath()) ('rh25_' + [Guid]::NewGuid().ToString('N'))\n"
            "New-Item -ItemType Directory -Path $td | Out-Null\n"
            "try {\n"
            "    $p = Join-Path $td 'cfg.txt'\n"
            "    $b = Join-Path $td 'bak'\n"
            "    $r1 = Update-FileAtomic $p 'v1' $b\n"
            "    if (-not $r1.Changed -or $null -ne $r1.BackupPath) { exit 1 }\n"
            "    $r2 = Update-FileAtomic $p 'v1' $b\n"
            "    if ($r2.Changed -or (Test-Path $b)) { exit 2 }\n"
            "    $threw = $false\n"
            "    try { [void](Update-FileAtomic $p 'bad' $b { param($f) return $false }) } catch { $threw = $true }\n"
            "    if (-not $threw -or (Get-Content -LiteralPath $p -Raw) -ne 'v1' -or (Test-Path $b)) { exit 3 }\n"
            "    $r3 = Update-FileAtomic $p 'v2' $b { param($f) return $true }\n"
            "    if (-not $r3.Changed -or -not (Test-Path $r3.BackupPath)) { exit 4 }\n"
            "    if ((Get-Content -LiteralPath $p -Raw) -ne 'v2' -or (Get-Content -LiteralPath $r3.BackupPath -Raw) -ne 'v1') { exit 5 }\n"
            "    Write-Output 'PS51_EXEC_OK'\n"
            "} finally { Remove-Item -LiteralPath $td -Recurse -Force -ErrorAction SilentlyContinue }\n"
        ),
    ))

    # ── RH26: Windows CRT CommandLineToArgvW Argument Quoter ──
    tasks.append(_ps_task(
        "rh26_ps51_win_argv_quoter",
        "ps51-native-argv-quoting",
        (
            "Write a Windows PowerShell 5.1 function `Format-WinArgv([string[]]$ArgsList)` that joins `$ArgsList` into a single "
            "Windows CRT (`CommandLineToArgvW`) safe command-line string:\n"
            "- Empty string `''` -> `'\"\"'`.\n"
            "- Arguments without spaces/tabs/quotes may remain unquoted (or safely quoted).\n"
            "- Inside quotes: any run of `K` backslashes immediately before a literal `\"` becomes `2K + 1` backslashes + `\"`; "
            "any run of `K` backslashes immediately before the closing quote becomes `2K` backslashes + `\"` (classic `C:\\path\\` -> `\"C:\\path\\\\\"` rule!).\n"
            "- Tested by passing the resulting string to real `python.exe` via `System.Diagnostics.ProcessStartInfo.Arguments` and verifying `sys.argv[1:]` round-trips EXACTLY!"
        ),
        golden_ps=(
            "function Format-WinArgv([string[]]$ArgsList) {\n"
            "    $parts = New-Object System.Collections.ArrayList\n"
            "    foreach ($a in $ArgsList) {\n"
            "        if ($null -eq $a -or $a.Length -eq 0) {\n"
            "            [void]$parts.Add('\"\"')\n"
            "            continue\n"
            "        }\n"
            "        if ($a -notmatch '[\\s\"]') {\n"
            "            [void]$parts.Add($a)\n"
            "            continue\n"
            "        }\n"
            "        $sb = New-Object System.Text.StringBuilder\n"
            "        [void]$sb.Append('\"')\n"
            "        $bs = 0\n"
            "        for ($i = 0; $i -lt $a.Length; $i++) {\n"
            "            $c = $a[$i]\n"
            "            if ($c -eq '\\') {\n"
            "                $bs++\n"
            "            } elseif ($c -eq '\"') {\n"
            "                [void]$sb.Append(('\\' * ($bs * 2 + 1)))\n"
            "                [void]$sb.Append('\"')\n"
            "                $bs = 0\n"
            "            } else {\n"
            "                if ($bs -gt 0) { [void]$sb.Append(('\\' * $bs)); $bs = 0 }\n"
            "                [void]$sb.Append($c)\n"
            "            }\n"
            "        }\n"
            "        if ($bs -gt 0) { [void]$sb.Append(('\\' * ($bs * 2))) }\n"
            "        [void]$sb.Append('\"')\n"
            "        [void]$parts.Add($sb.ToString())\n"
            "    }\n"
            "    return ($parts -join ' ')\n"
            "}\n"
        ),
        test_ps=(
            "$cases = @('simple', 'hello world', '', 'C:\\Program Files\\App\\', 'say \"hi\"', 'a\\\\\"b', 'tail\\\\')\n"
            "$pyArgs = @('-c', 'import sys,json; print(json.dumps(sys.argv[1:]))') + $cases\n"
            "$argStr = Format-WinArgv $pyArgs\n"
            "$psi = New-Object System.Diagnostics.ProcessStartInfo\n"
            "$psi.FileName = 'python'\n"
            "$psi.Arguments = $argStr\n"
            "$psi.UseShellExecute = $false\n"
            "$psi.RedirectStandardOutput = $true\n"
            "$p = [System.Diagnostics.Process]::Start($psi)\n"
            "$out = $p.StandardOutput.ReadToEnd()\n"
            "$p.WaitForExit()\n"
            "$got = $out | ConvertFrom-Json\n"
            "if ($got.Count -ne $cases.Count) { exit 1 }\n"
            "for ($i = 0; $i -lt $cases.Count; $i++) { if ($got[$i] -ne $cases[$i]) { exit (10 + $i) } }\n"
            "Write-Output 'PS51_EXEC_OK'\n"
        ),
    ))

    # ── RH27: SemVer 2.0 Precedence & Caret/Tilde Range Matcher ──
    tasks.append(_ps_task(
        "rh27_ps51_semver2_matcher",
        "ps51-release-semver",
        (
            "Write two Windows PowerShell 5.1 functions:\n"
            "1. `Compare-SemVer([string]$A, [string]$B) -> [int]` (`-1`, `0`, `1`) following SemVer 2.0.0 strictly:\n"
            "   - Ignore `+build` metadata in precedence.\n"
            "   - Pre-release (`-alpha.1`) has LOWER precedence than release (`1.0.0-alpha < 1.0.0`).\n"
            "   - Compare dot-separated pre-release identifiers: numeric identifiers compared numerically (`2 < 10`), alphanumeric lexically (`alpha < beta`), numeric < alphanumeric (`1 < alpha`), fewer fields < more fields when prefix matches (`alpha < alpha.1`).\n"
            "2. `Test-SemVerRange([string]$Version, [string]$Range) -> [bool]` supporting space-separated AND constraints (`>=`, `<=`, `>`, `<`, `=`, `^` caret including `^0.2.3 -> >=0.2.3 <0.3.0` and `^0.0.3 -> >=0.0.3 <0.0.4`, and `~` tilde `~1.2.3 -> >=1.2.3 <1.3.0`)."
        ),
        golden_ps=(
            "function Parse-SemVerObj([string]$V) {\n"
            "    $m = [regex]::Match($V.Trim(), '^(\\d+)\\.(\\d+)\\.(\\d+)(?:-([0-9A-Za-z.-]+))?(?:\\+([0-9A-Za-z.-]+))?$')\n"
            "    if (-not $m.Success) { throw \"Invalid SemVer: $V\" }\n"
            "    $pre = if ($m.Groups[4].Success) { ,($m.Groups[4].Value -split '\\.') } else { ,@() }\n"
            "    return [PSCustomObject]@{ Major=[int]$m.Groups[1].Value; Minor=[int]$m.Groups[2].Value; Patch=[int]$m.Groups[3].Value; Pre=$pre }\n"
            "}\n"
            "function Compare-SemVer([string]$A, [string]$B) {\n"
            "    $va = Parse-SemVerObj $A; $vb = Parse-SemVerObj $B\n"
            "    foreach ($f in @('Major','Minor','Patch')) {\n"
            "        if ($va.$f -lt $vb.$f) { return -1 }\n"
            "        if ($va.$f -gt $vb.$f) { return 1 }\n"
            "    }\n"
            "    $pa = $va.Pre; $pb = $vb.Pre\n"
            "    if ($pa.Count -eq 0 -and $pb.Count -eq 0) { return 0 }\n"
            "    if ($pa.Count -eq 0) { return 1 }\n"
            "    if ($pb.Count -eq 0) { return -1 }\n"
            "    $lim = [Math]::Min($pa.Count, $pb.Count)\n"
            "    for ($i = 0; $i -lt $lim; $i++) {\n"
            "        $x = $pa[$i]; $y = $pb[$i]\n"
            "        if ($x -eq $y) { continue }\n"
            "        $xn = $x -match '^\\d+$'; $yn = $y -match '^\\d+$'\n"
            "        if ($xn -and $yn) { return ([int]$x).CompareTo([int]$y) }\n"
            "        if ($xn -and -not $yn) { return -1 }\n"
            "        if (-not $xn -and $yn) { return 1 }\n"
            "        $cmp = [string]::CompareOrdinal($x, $y)\n"
            "        if ($cmp -lt 0) { return -1 } else { return 1 }\n"
            "    }\n"
            "    return $pa.Count.CompareTo($pb.Count)\n"
            "}\n"
            "function Test-SemVerRange([string]$Version, [string]$Range) {\n"
            "    $tokens = @($Range.Trim() -split '\\s+' | Where-Object { $_ -ne '' })\n"
            "    foreach ($t in $tokens) {\n"
            "        if ($t.StartsWith('^')) {\n"
            "            $base = $t.Substring(1)\n"
            "            $vo = Parse-SemVerObj $base\n"
            "            if ($vo.Major -gt 0) { $hi = \"$($vo.Major + 1).0.0\" }\n"
            "            elseif ($vo.Minor -gt 0) { $hi = \"0.$($vo.Minor + 1).0\" }\n"
            "            else { $hi = \"0.0.$($vo.Patch + 1)\" }\n"
            "            if ((Compare-SemVer $Version $base) -lt 0 -or (Compare-SemVer $Version $hi) -ge 0) { return $false }\n"
            "        } elseif ($t.StartsWith('~')) {\n"
            "            $base = $t.Substring(1)\n"
            "            $vo = Parse-SemVerObj $base\n"
            "            $hi = \"$($vo.Major).$($vo.Minor + 1).0\"\n"
            "            if ((Compare-SemVer $Version $base) -lt 0 -or (Compare-SemVer $Version $hi) -ge 0) { return $false }\n"
            "        } elseif ($t.StartsWith('>=')) {\n"
            "            if ((Compare-SemVer $Version $t.Substring(2)) -lt 0) { return $false }\n"
            "        } elseif ($t.StartsWith('<=')) {\n"
            "            if ((Compare-SemVer $Version $t.Substring(2)) -gt 0) { return $false }\n"
            "        } elseif ($t.StartsWith('>')) {\n"
            "            if ((Compare-SemVer $Version $t.Substring(1)) -le 0) { return $false }\n"
            "        } elseif ($t.StartsWith('<')) {\n"
            "            if ((Compare-SemVer $Version $t.Substring(1)) -ge 0) { return $false }\n"
            "        } elseif ($t.StartsWith('=')) {\n"
            "            if ((Compare-SemVer $Version $t.Substring(1)) -ne 0) { return $false }\n"
            "        } else {\n"
            "            if ((Compare-SemVer $Version $t) -ne 0) { return $false }\n"
            "        }\n"
            "    }\n"
            "    return $true\n"
            "}\n"
        ),
        test_ps=(
            "if ((Compare-SemVer '1.0.0-alpha' '1.0.0-alpha.1') -ne -1) { exit 1 }\n"
            "if ((Compare-SemVer '1.0.0-alpha.2' '1.0.0-alpha.10') -ne -1) { exit 2 }\n"
            "if ((Compare-SemVer '1.0.0-alpha.1' '1.0.0-alpha.beta') -ne -1) { exit 3 }\n"
            "if ((Compare-SemVer '1.0.0-rc.1' '1.0.0') -ne -1) { exit 4 }\n"
            "if ((Compare-SemVer '1.2.3+build1' '1.2.3+build99') -ne 0) { exit 5 }\n"
            "if (-not (Test-SemVerRange '1.9.0' '^1.2.3')) { exit 6 }\n"
            "if (Test-SemVerRange '2.0.0' '^1.2.3') { exit 7 }\n"
            "if (-not (Test-SemVerRange '0.2.9' '^0.2.3') -or (Test-SemVerRange '0.3.0' '^0.2.3')) { exit 8 }\n"
            "if (-not (Test-SemVerRange '0.0.3' '^0.0.3') -or (Test-SemVerRange '0.0.4' '^0.0.3')) { exit 9 }\n"
            "if (-not (Test-SemVerRange '1.2.9' '~1.2.3') -or (Test-SemVerRange '1.3.0' '~1.2.3')) { exit 10 }\n"
            "Write-Output 'PS51_EXEC_OK'\n"
        ),
    ))

    # ── RH28: Comment-Preserving INI Section Patcher ──
    tasks.append(_ps_task(
        "rh28_ps51_ini_section_patcher",
        "ps51-ini-patcher",
        (
            "Write a Windows PowerShell 5.1 function `Set-IniValue([string]$Text, [string]$Section, [string]$Key, [string]$Value)` "
            "that updates an INI string while preserving all `;`/`#` comments, blank lines, and ordering of other sections/keys:\n"
            "- Match `[Section]` and `Key` case-insensitively.\n"
            "- If `$Key` exists in `$Section`, replace its value in-place (preserving key line position).\n"
            "- If `$Section` exists without `$Key`, insert `$Key=$Value` right after the last non-blank line inside `$Section` (before the next `[Section]` header).\n"
            "- If `$Section` does not exist, append `[Section]` and `$Key=$Value` at the end.\n"
            "- Do NOT modify identical key names that belong to OTHER sections!"
        ),
        golden_ps=(
            "function Set-IniValue([string]$Text, [string]$Section, [string]$Key, [string]$Value) {\n"
            "    $norm = $Text -replace \"`r`n\", \"`n\"\n"
            "    $lines = New-Object System.Collections.ArrayList\n"
            "    if ($norm.Length -gt 0) { foreach ($ln in ($norm -split \"`n\")) { [void]$lines.Add($ln) } }\n"
            "    $secStart = -1; $secEnd = $lines.Count\n"
            "    for ($i = 0; $i -lt $lines.Count; $i++) {\n"
            "        $m = [regex]::Match($lines[$i], '^\\s*\\[([^\\]]+)\\]\\s*$')\n"
            "        if ($m.Success) {\n"
            "            if ($secStart -ge 0) { $secEnd = $i; break }\n"
            "            if ($m.Groups[1].Value.Trim().Equals($Section, [StringComparison]::OrdinalIgnoreCase)) {\n"
            "                $secStart = $i\n"
            "            }\n"
            "        }\n"
            "    }\n"
            "    if ($secStart -ge 0) {\n"
            "        for ($i = $secStart + 1; $i -lt $secEnd; $i++) {\n"
            "            $t = $lines[$i].TrimStart()\n"
            "            if ($t.StartsWith(';') -or $t.StartsWith('#') -or $t -eq '') { continue }\n"
            "            $eq = $lines[$i].IndexOf('=')\n"
            "            if ($eq -gt 0) {\n"
            "                $k = $lines[$i].Substring(0, $eq).Trim()\n"
            "                if ($k.Equals($Key, [StringComparison]::OrdinalIgnoreCase)) {\n"
            "                    $lines[$i] = \"$k=$Value\"\n"
            "                    return ($lines -join \"`n\")\n"
            "                }\n"
            "            }\n"
            "        }\n"
            "        $insertAt = $secEnd\n"
            "        while ($insertAt -gt ($secStart + 1) -and $lines[$insertAt - 1].Trim() -eq '') { $insertAt-- }\n"
            "        $lines.Insert($insertAt, \"$Key=$Value\")\n"
            "        return ($lines -join \"`n\")\n"
            "    }\n"
            "    if ($lines.Count -gt 0 -and $lines[$lines.Count - 1].Trim() -ne '') { [void]$lines.Add('') }\n"
            "    [void]$lines.Add(\"[$Section]\")\n"
            "    [void]$lines.Add(\"$Key=$Value\")\n"
            "    return ($lines -join \"`n\")\n"
            "}\n"
        ),
        test_ps=(
            "$ini = \"; header comment`n[Alpha]`nPort=8080`n`n[Beta]`n# beta comment`nPort=9090`n\"\n"
            "$r1 = Set-IniValue $ini 'beta' 'port' '7777'\n"
            "if ($r1 -notmatch '(?m)^Port=8080$' -or $r1 -notmatch '(?m)^Port=7777$' -or $r1 -notmatch '; header comment' -or $r1 -notmatch '# beta comment') { exit 1 }\n"
            "$r2 = Set-IniValue $r1 'Alpha' 'Host' '127.0.0.1'\n"
            "if ($r2 -notmatch '(?s)\\[Alpha\\].*Port=8080.*Host=127\\.0\\.0\\.1.*\\[Beta\\]') { exit 2 }\n"
            "$r3 = Set-IniValue $r2 'Gamma' 'Mode' 'fast'\n"
            "if ($r3 -notmatch '(?s)\\[Gamma\\]\\s*Mode=fast') { exit 3 }\n"
            "Write-Output 'PS51_EXEC_OK'\n"
        ),
    ))

    # ── RH29: Deadlock-Free Large-Buffer Process Execution + Timeout ──
    tasks.append(_ps_task(
        "rh29_ps51_async_proc_no_deadlock",
        "ps51-process-pipe-deadlock",
        (
            "Write a Windows PowerShell 5.1 function `Invoke-BoundedProc([string]$FileName, [string]$Arguments, [int]$TimeoutMs = 5000)`:\n"
            "- Launches `$FileName` with `$Arguments` (`UseShellExecute = $false`, redirecting BOTH stdout and stderr).\n"
            "- **CRITICAL .NET Pipe Deadlock Trap**: Must drain stdout AND stderr **asynchronously/concurrently** (`ReadToEndAsync()` or `BeginOutputReadLine`/`BeginErrorReadLine`) so a child writing `> 128 KB` to BOTH stdout AND stderr simultaneously NEVER deadlocks!\n"
            "- If the child exceeds `$TimeoutMs`, kill it cleanly and return `[PSCustomObject]@{ExitCode=-1; TimedOut=$true; StdOut=...; StdErr=...}`.\n"
            "- Otherwise return `[PSCustomObject]@{ExitCode=$p.ExitCode; TimedOut=$false; StdOut=$out; StdErr=$err}`."
        ),
        golden_ps=(
            "function Invoke-BoundedProc([string]$FileName, [string]$Arguments, [int]$TimeoutMs = 5000) {\n"
            "    $psi = New-Object System.Diagnostics.ProcessStartInfo\n"
            "    $psi.FileName = $FileName\n"
            "    $psi.Arguments = $Arguments\n"
            "    $psi.UseShellExecute = $false\n"
            "    $psi.CreateNoWindow = $true\n"
            "    $psi.RedirectStandardOutput = $true\n"
            "    $psi.RedirectStandardError = $true\n"
            "    $p = New-Object System.Diagnostics.Process\n"
            "    $p.StartInfo = $psi\n"
            "    [void]$p.Start()\n"
            "    $tOut = $p.StandardOutput.ReadToEndAsync()\n"
            "    $tErr = $p.StandardError.ReadToEndAsync()\n"
            "    $exited = $p.WaitForExit($TimeoutMs)\n"
            "    if (-not $exited) {\n"
            "        try { $p.Kill() } catch {}\n"
            "        try { [void]$p.WaitForExit(1000) } catch {}\n"
            "        $so = if ($tOut.Wait(500)) { $tOut.Result } else { '' }\n"
            "        $se = if ($tErr.Wait(500)) { $tErr.Result } else { '' }\n"
            "        $p.Dispose()\n"
            "        return [PSCustomObject]@{ ExitCode = -1; TimedOut = $true; StdOut = $so; StdErr = $se }\n"
            "    }\n"
            "    [void][System.Threading.Tasks.Task]::WaitAll(@($tOut, $tErr))\n"
            "    $code = $p.ExitCode\n"
            "    $p.Dispose()\n"
            "    return [PSCustomObject]@{ ExitCode = $code; TimedOut = $false; StdOut = $tOut.Result; StdErr = $tErr.Result }\n"
            "}\n"
        ),
        test_ps=(
            "# 1. Write 150KB to BOTH stderr and stdout simultaneously (sync ReadToEnd deadlocks here!)\n"
            "$r1 = Invoke-BoundedProc 'python' '-c \"import sys; sys.stderr.write(\\\"E\\\"*150000); sys.stdout.write(\\\"O\\\"*150000)\"' 5000\n"
            "if ($r1.TimedOut -or $r1.ExitCode -ne 0 -or $r1.StdOut.Length -ne 150000 -or $r1.StdErr.Length -ne 150000) { exit 1 }\n"
            "# 2. Timeout enforcement\n"
            "$r2 = Invoke-BoundedProc 'python' '-c \"import time; time.sleep(10)\"' 400\n"
            "if (-not $r2.TimedOut -or $r2.ExitCode -ne -1) { exit 2 }\n"
            "Write-Output 'PS51_EXEC_OK'\n"
        ),
    ))

    # ── RH30: Full .env Parser with Quotes, Escapes & Variable Expansion ──
    tasks.append(_ps_task(
        "rh30_ps51_dotenv_expander",
        "ps51-dotenv-loader",
        (
            "Write a Windows PowerShell 5.1 function `Parse-DotEnv([string]$Text)` returning `[ordered]@{}` under `StrictMode -Version Latest`:\n"
            "- Skip blank lines and `#` full-line comments; support optional leading `export ` prefix.\n"
            "- Single-quoted `'...'` values are **100% literal** (NO escape processing, NO `${VAR}` expansion, `#` inside quotes kept).\n"
            "- Double-quoted `\"...\"` values process `\\n`, `\\t`, `\\\"`, `\\\\` AND expand `${VAR}` referencing earlier parsed keys (missing key expands to `''`).\n"
            "- Unquoted values strip trailing inline `# comment` (preceded by whitespace), trim whitespace, and expand `${VAR}`."
        ),
        golden_ps=(
            "function Parse-DotEnv([string]$Text) {\n"
            "    $map = [ordered]@{}\n"
            "    $norm = $Text -replace \"`r`n\", \"`n\"\n"
            "    foreach ($rawLine in ($norm -split \"`n\")) {\n"
            "        $line = $rawLine.Trim()\n"
            "        if ($line -eq '' -or $line.StartsWith('#')) { continue }\n"
            "        if ($line -match '^export\\s+(.+)$') { $line = $Matches[1].Trim() }\n"
            "        $eq = $line.IndexOf('=')\n"
            "        if ($eq -le 0) { continue }\n"
            "        $k = $line.Substring(0, $eq).Trim()\n"
            "        $vraw = $line.Substring($eq + 1).Trim()\n"
            "        if ($vraw.Length -ge 2 -and $vraw.StartsWith(\"'\")) {\n"
            "            $end = $vraw.IndexOf(\"'\", 1)\n"
            "            $val = if ($end -gt 0) { $vraw.Substring(1, $end - 1) } else { $vraw.Substring(1) }\n"
            "        } elseif ($vraw.Length -ge 2 -and $vraw.StartsWith('\"')) {\n"
            "            $sb = New-Object System.Text.StringBuilder\n"
            "            $i = 1\n"
            "            while ($i -lt $vraw.Length) {\n"
            "                $c = $vraw[$i]\n"
            "                if ($c -eq '\\' -and ($i + 1 -lt $vraw.Length)) {\n"
            "                    $n = $vraw[$i + 1]\n"
            "                    if ($n -eq 'n') { [void]$sb.Append(\"`n\") }\n"
            "                    elseif ($n -eq 't') { [void]$sb.Append(\"`t\") }\n"
            "                    elseif ($n -eq '\"') { [void]$sb.Append('\"') }\n"
            "                    elseif ($n -eq '\\') { [void]$sb.Append('\\') }\n"
            "                    else { [void]$sb.Append($n) }\n"
            "                    $i += 2; continue\n"
            "                }\n"
            "                if ($c -eq '\"') { break }\n"
            "                [void]$sb.Append($c); $i++\n"
            "            }\n"
            "            $val = [regex]::Replace($sb.ToString(), '\\$\\{([A-Za-z0-9_]+)\\}', { param($m) $kn = $m.Groups[1].Value; if ($map.Contains($kn)) { return [string]$map[$kn] } else { return '' } })\n"
            "        } else {\n"
            "            $vclean = [regex]::Replace($vraw, '\\s+#.*$', '').Trim()\n"
            "            $val = [regex]::Replace($vclean, '\\$\\{([A-Za-z0-9_]+)\\}', { param($m) $kn = $m.Groups[1].Value; if ($map.Contains($kn)) { return [string]$map[$kn] } else { return '' } })\n"
            "        }\n"
            "        $map[$k] = $val\n"
            "    }\n"
            "    return $map\n"
            "}\n"
        ),
        test_ps=(
            "$envTxt = @'\n"
            "# top comment\n"
            "export HOST=127.0.0.1 # inline comment\n"
            "PORT=8079\n"
            "URL=\"http://${HOST}:${PORT}/v1\\nnext\"\n"
            "LITERAL='${HOST} # not a comment \\n'\n"
            "MISSING=\"x${NO_SUCH}y\"\n"
            "'@\n"
            "$d = Parse-DotEnv $envTxt\n"
            "if ($d['HOST'] -ne '127.0.0.1' -or $d['PORT'] -ne '8079') { exit 1 }\n"
            "if ($d['URL'] -ne \"http://127.0.0.1:8079/v1`nnext\") { exit 2 }\n"
            "if ($d['LITERAL'] -ne '${HOST} # not a comment \\n') { exit 3 }\n"
            "if ($d['MISSING'] -ne 'xy') { exit 4 }\n"
            "Write-Output 'PS51_EXEC_OK'\n"
        ),
    ))

    assert len(tasks) == 10
    return tasks
