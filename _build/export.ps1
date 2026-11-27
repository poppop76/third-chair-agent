$ErrorActionPreference = "Stop"
$root = "E:\\PersonalProgram\\第三把椅子"
$docx = Join-Path $root "第三把椅子-项目立项书-v6.0.docx"
$outdir = Join-Path $root "_build\\qa"
New-Item -ItemType Directory -Force -Path $outdir | Out-Null
$pdf = Join-Path $outdir "第三把椅子-项目立项书-v6.0.pdf"
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
$doc = $word.Documents.Open($docx, $false, $false, $false)
foreach ($toc in $doc.TablesOfContents) { $toc.Update() }
$doc.Fields.Update() | Out-Null
$doc.Repaginate()
Write-Output ("pages = " + $doc.ComputeStatistics(2))
$doc.Save()
$doc.ExportAsFixedFormat($pdf, 17)
$doc.Close(0)
try { $word.Quit() } catch {}
Write-Output "PDF: $pdf"

# Word 关掉后，把目录里的 HYPERLINK 域换成真正的 <w:hyperlink> 元素。
# 原因：Word 自己写的是「域」，Word 里能点，但 WPS / Pages / Google Docs
# 只认元素，遇到域就不跳。换成元素后所有阅读器都跳得动。

# 找一个带 lxml 的 Python（转换目录超链接要用）。
function Get-Py {
    $cands = @(
        "$root\.venv\Scripts\python.exe",
        "$env:USERPROFILE\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe",
        "python"
    )
    foreach ($c in $cands) {
        if (-not $c) { continue }
        if ($c -match "[\\/]") {
            if (-not (Test-Path $c)) { continue }
        }
        & $c -c "import lxml" 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { return $c }
    }
    throw "no python with lxml found (pip install lxml)"
}
$py = Get-Py
& $py "$root\_build\fix_toc_links.py" $docx

