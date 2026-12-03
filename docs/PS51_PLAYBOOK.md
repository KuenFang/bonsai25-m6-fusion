# Windows PowerShell 5.1 實戰防錯鐵律與權威寫法手冊

> 本手冊整理自本機實測 `powershell.exe` (Desktop 5.1) 踩坑實戰，適用於 Codex、DSH、Bonsai 2.5 及所有自動化腳本。

## 1. PowerShell 5.1 嚴禁使用的 PS 7+ / 其他語言寫法
- **禁用運算子**：`??`、`??=`、`?.`、`?[]`、三元 `cond ? a : b`（改用 `if ($cond) { a } else { b }`）、管線鏈 `&&` / `||`（改用分號＋檢查 `$LASTEXITCODE` 或 `$?`）。
- **禁用不存在的 Cmdlet 參數**：
  - `ConvertFrom-Json` 在 PS 5.1 **沒有 `-AsHashtable`**。
  - `ConvertTo-Json` **沒有 `-NoTypeInformation`**（那是 `Export-Csv` 才有的參數！），且 PS 5.1 預設只有 **`-Depth 2`**，巢狀超過 2 層必加 `-Depth 20`（或 `-Depth 100`）。
  - `Invoke-RestMethod` 在 PS 5.1 **沒有 `-SkipCertificateCheck`**，且伺服器未回 `charset=utf-8` 時中文會亂碼；改用 `Invoke-WebRequest -UseBasicParsing` 讀取 `RawContentStream` 的 UTF-8 位元組，或 `[System.Net.WebClient]` 設定 `Encoding = [System.Text.Encoding]::UTF8`。
  - `Join-Path` 在 PS 5.1 **最多只能接兩個位置參數** `Join-Path $a $b`，三層須巢狀 `Join-Path (Join-Path $a $b) $c`。
  - `Out-File` / `Set-Content` 在 PS 5.1 **沒有 `-Encoding UTF8NoBOM`**，而且 `-Encoding UTF8` **會偷加 BOM (`EF BB BF`)**！

## 2. 六大高頻語法與執行期隱性陷阱（Bonsai 2.5 曾實測踩坑）
1. **呼叫 PowerShell 函式絕不加 C 風格小括號包參數**：
   - ❌ 錯誤：`$list.Add(ConvertTo-DeepHashtable($item))` → PS 會把 `($item)` 當成表達式或於方法參數內解析失敗。
   - ✅ 正確：**`$null = $list.Add((ConvertTo-DeepHashtable $item))`**（整個函式呼叫外圍用一組括號包住，參數之間只用空格！）。
2. **單引號字串 `'...'` 內跳脫單引號絕不用 `\'`**：
   - ❌ 錯誤：`'(?:"([^"]*)"|\'([^\']*)\')'` → 在 PowerShell 會直接語法解析爆炸！
   - ✅ 正確：單引號內要把字面單引號寫成**兩個連續單引號 `''`**，或改用雙引號包正則。
3. **陣列回傳被管線自動拆包（Unrolling）**：
   - 函式回傳 0 筆或 1 筆陣列 `@()` / `@('x')` 時，直接 `return $res` 會被拆成 `$null` 或純字串 `'x'`（不再是 `[array]`）！
   - ✅ 正確：永遠用一元逗號回傳 **`return ,([object[]]$res)`**，或 **`Write-Output -NoEnumerate ([object[]]$res)`**。
4. **`$null` 永遠放左邊 + 迴圈跳過 `$null` 元素**：
   - 若 `$arr = @($null, 'abc')`，`$arr -eq $null` 會進行陣列過濾並回傳 `@($null)`（視為 `$true`！）。
   - ✅ 正確：一律寫 **`if ($null -eq $Running) { return $false }`**；走訪陣列前先寫 **`if ($null -eq $r) { continue }`**；對 `$r` 呼叫字串方法前先轉型或檢查 `$s = [string]$r`（避免對 `[ScriptBlock]` 呼叫 `.ToLowerInvariant()`）。
5. **.NET 泛型類別寫法（如 `List`）**：
   - ❌ 錯誤：`[System.Collections.Generic.List]` → PS 5.1 必報 `Unable to find type`！
   - ✅ 正確：必須帶具體型別參數，例如 `New-Object 'System.Collections.Generic.List[object]'` 或 `New-Object 'System.Collections.Generic.List[string]'`；更建議用簡單可靠的 `New-Object System.Collections.ArrayList`。
   - 跑 `Parser::ParseInput` 語法檢查時最簡寫法：
     ```powershell
     [System.Management.Automation.Language.Token[]]$tokens = $null
     [System.Management.Automation.Language.ParseError[]]$errors = $null
     $ast = [System.Management.Automation.Language.Parser]::ParseInput($Code, [ref]$tokens, [ref]$errors)
     ```
6. **單行 `powershell -Command` 禁 `@'...'@` 與 UTF-8 無 BOM 寫檔**：
   - 寫檔標準：`[IO.File]::WriteAllText($Path, $Content, (New-Object System.Text.UTF8Encoding $false))`。
   - 讀檔標準：`[IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8)`。
   - `Start-Process -PassThru` 取退出碼：在 `$p.WaitForExit()` 前先寫 `$null = $p.Handle`。

## 3. 常見標準範本（可直接複用）
- **遞迴 `ConvertTo-DeepHashtable`（取代 `-AsHashtable`）**：
  ```powershell
  function ConvertTo-DeepHashtable($Obj) {
    if ($null -eq $Obj) { return $null }
    if ($Obj -is [System.Collections.IDictionary]) {
      $ht = @{}
      foreach ($k in $Obj.Keys) { $ht[$k] = (ConvertTo-DeepHashtable $Obj[$k]) }
      return $ht
    }
    if ($Obj -is [System.Management.Automation.PSCustomObject]) {
      $ht = @{}
      foreach ($p in $Obj.PSObject.Properties) { $ht[$p.Name] = (ConvertTo-DeepHashtable $p.Value) }
      return $ht
    }
    if (($Obj -is [System.Collections.IEnumerable]) -and -not ($Obj -is [string])) {
      $list = New-Object System.Collections.ArrayList
      foreach ($item in $Obj) { $null = $list.Add((ConvertTo-DeepHashtable $item)) }
      return ,([object[]]$list.ToArray())
    }
    return $Obj
  }
  ```
- **純淨字串比對＋防 `$null`（PS `-contains` 本身不分大小寫）**：
  ```powershell
  function Test-GameActive($Running, $WatchList) {
    if ($null -eq $Running -or $null -eq $WatchList) { return $false }
    $set = @{}
    foreach ($w in @($WatchList)) {
      if ($null -ne $w) { $set[([string]$w).ToLowerInvariant()] = $true }
    }
    foreach ($r in @($Running)) {
      if ($null -eq $r) { continue }
      if ($set.ContainsKey(([string]$r).ToLowerInvariant())) { return $true }
    }
    return $false
  }
  ```
