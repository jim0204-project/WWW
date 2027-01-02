# Windows 內建的文字辨識（OCR）。由 ocr.py 啟動：標準輸入送 BMP（前面 4 個位元組是長度），標準輸出回文字（base64）。圖片不會離開這台電腦。
$ErrorActionPreference = 'Stop'
$in = [Console]::OpenStandardInput(); $out = New-Object IO.StreamWriter([Console]::OpenStandardOutput()); $out.AutoFlush = $true
function Say($s) { $out.WriteLine([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($s))) }
function Fill($n) {
  $b = New-Object byte[] $n; $at = 0
  while ($at -lt $n) { $k = $in.Read($b, $at, $n - $at); if ($k -le 0) { return $null }; $at += $k }
  return ,$b
}
try {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  [void][Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
  [void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
  [void][Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType = WindowsRuntime]
  [void][Windows.Globalization.Language, Windows.Foundation, ContentType = WindowsRuntime]
  $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  function Get-Result($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(); $t.Result }
  $langs = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag })
  $tag = @(($langs -like 'zh-Hant*') + ($langs -like 'zh*'))[0]
  $engine = if ($tag) { [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language $tag)) } else { [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
  if (-not $engine -and $langs.Count) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language $langs[0])) }
  if (-not $engine) { Say 'none'; exit }
  Say ('ready ' + $engine.RecognizerLanguage.LanguageTag)
} catch { Say 'none'; exit }
while ($head = Fill 4) {
  $data = Fill ([BitConverter]::ToInt32($head, 0)); if ($null -eq $data) { break }
  try {
    $stream = [IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream((New-Object IO.MemoryStream(,$data)))
    $decoder = Get-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bmp = Get-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $r = Get-Result ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
    Say ('+' + (@($r.Lines | ForEach-Object { $_.Text }) -join "`n")); $bmp.Dispose(); $stream.Dispose()
  } catch { Say ('-' + $_) }
}
