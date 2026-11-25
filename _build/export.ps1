$ErrorActionPreference = "Stop"
$root = "E:\\PersonalProgram\\第三把椅子"
$docx = Join-Path $root "第三把椅子-项目立项书-v4.15.docx"
$outdir = Join-Path $root "_build\\qa"
New-Item -ItemType Directory -Force -Path $outdir | Out-Null
$pdf = Join-Path $outdir "第三把椅子-项目立项书-v4.15.pdf"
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
