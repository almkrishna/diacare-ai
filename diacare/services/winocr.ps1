# Reads text from an image with the OCR engine that ships with Windows 10/11.
# Nothing has to be installed. Called by diacare/services/extraction.py.
#
#   powershell -NoProfile -File winocr.ps1 -Probe          -> "OK <language>" if OCR is usable
#   powershell -NoProfile -File winocr.ps1 -Path image.png -> one word per line: X<TAB>Y<TAB>W<TAB>H<TAB>text
#
# Exit codes: 0 ok, 2 error (message on stderr), 3 no OCR language installed.
param(
    [string]$Path = '',
    [switch]$Probe
)

$ErrorActionPreference = 'Stop'
try {
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Storage.FileAccessMode, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics, ContentType = WindowsRuntime]
    $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType = WindowsRuntime]

    # WinRT calls are asynchronous; turn each one into a .NET task and wait for it.
    $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1

    function Wait-WinRt($Operation, [Type]$ResultType) {
        $task = $asTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
        $null = $task.Wait(60000)
        return $task.Result
    }

    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    if ($null -eq $engine) {
        $english = New-Object Windows.Globalization.Language 'en-US'
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($english)
    }
    if ($null -eq $engine) {
        [Console]::Error.WriteLine('No Windows OCR language pack is installed.')
        exit 3
    }
    if ($Probe) {
        [Console]::Out.WriteLine('OK ' + $engine.RecognizerLanguage.LanguageTag)
        exit 0
    }

    $full = (Resolve-Path -LiteralPath $Path).ProviderPath
    $file = Wait-WinRt ([Windows.Storage.StorageFile]::GetFileFromPathAsync($full)) ([Windows.Storage.StorageFile])
    $stream = Wait-WinRt ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Wait-WinRt ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Wait-WinRt ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $result = Wait-WinRt ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

    $inv = [System.Globalization.CultureInfo]::InvariantCulture
    foreach ($line in $result.Lines) {
        foreach ($word in $line.Words) {
            $r = $word.BoundingRect
            $text = ($word.Text -replace "[`t`r`n]", ' ')
            [Console]::Out.WriteLine(([string]::Format($inv, "{0:F1}`t{1:F1}`t{2:F1}`t{3:F1}`t{4}", $r.X, $r.Y, $r.Width, $r.Height, $text)))
        }
    }
    exit 0
}
catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 2
}
