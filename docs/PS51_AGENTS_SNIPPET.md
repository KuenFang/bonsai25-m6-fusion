# Windows PowerShell 5.1 硬性語法與實戰防錯鐵律（可貼入 Codex / DSH AGENTS.md）

- **嚴禁 PS 7+ 寫法**：禁用 `??`、`?.`、三元 `?:`、`&&` / `||`、`ConvertFrom-Json -AsHashtable`、`Invoke-RestMethod -SkipCertificateCheck`、`-Encoding UTF8NoBOM`、三參數 `Join-Path 'a' 'b' 'c'`。
- **高頻隱性踩坑 6 鐵律（寫 PS 必逐條檢查）**：
  1. **呼叫 PS 函式絕不加 `Foo($x)` 括號**：方法參數內包成 `(Foo $x)`（如 `$null = $list.Add((ConvertTo-DeepHashtable $item))`），否則解析失敗或參數變陣列。
  2. **單引號 `'...'` 內禁寫 `\'`**：要跳脫字面單引號一律寫兩個單引號 `''`。
  3. **`ConvertTo-Json` 禁加 `-NoTypeInformation`（那是 `Export-Csv`），巢狀物件必加 `-Depth 20`**（PS 5.1 預設 Depth=2 會截斷）。
  4. **函式回傳陣列防管線拆包**：一律 `return ,([object[]]$res)` 或 `Write-Output -NoEnumerate ([object[]]$res)`，避免 0 筆變 `$null`、1 筆變純字串。
  5. **`$null` 放左邊 + `.NET Generic` 必給型別**：寫 `$null -eq $x`、走訪陣列先 `if ($null -eq $r) { continue }`、先 `([string]$r)` 再呼叫 `.ToLowerInvariant()`；`List` 必給型別 `[System.Collections.Generic.List[object]]` 或改用 `System.Collections.ArrayList`；`Parser::ParseInput` 用 `[System.Management.Automation.Language.Token[]]$tokens = $null; [System.Management.Automation.Language.ParseError[]]$errors = $null`。
  6. **UTF-8 無 BOM 寫檔**：`[IO.File]::WriteAllText($p, $s, (New-Object System.Text.UTF8Encoding $false))`；`Start-Process -PassThru` 前取 `$null = $p.Handle`；寫完 `.ps1` 實測無語法錯才回報完成。
