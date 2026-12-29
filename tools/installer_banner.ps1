using namespace System.Drawing
using namespace System.Drawing.Drawing2D
# Render the installer sidebar at build time. No fonts, downloaded art or
# persistent build dependencies. Coordinates follow the NSIS 164 x 314 grid.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Destination)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
Add-Type -AssemblyName System.Drawing

function New-PanXuGradient([int]$Left, [int]$Top, [int]$Width, [int]$Height, [string]$Start, [string]$End, [single]$Angle) {
    [LinearGradientBrush]::new([Rectangle]::new($Left, $Top, $Width, $Height),
        [ColorTranslator]::FromHtml($Start), [ColorTranslator]::FromHtml($End), $Angle)
}

function New-PanXuPlate([single]$Offset) {
    $shape = [GraphicsPath]::new()
    $shape.AddBezier(74, 87, 79, 84, 85, 84, 90, 87)
    $shape.AddLine(90, 87, 143, 114)
    $shape.AddBezier(143, 114, 151, 118, 151, 122, 143, 126)
    $shape.AddLine(143, 126, 90, 153)
    $shape.AddBezier(90, 153, 85, 156, 79, 156, 74, 153)
    $shape.AddLine(74, 153, 21, 126)
    $shape.AddBezier(21, 126, 13, 122, 13, 118, 21, 114)
    $shape.CloseFigure()
    $translation = [Matrix]::new()
    try {
        $translation.Translate(0, $Offset)
        $shape.Transform($translation)
    } finally { $translation.Dispose() }
    $shape
}

$bitmap = [Bitmap]::new(328, 628, [Imaging.PixelFormat]::Format24bppRgb)
$canvas = [Graphics]::FromImage($bitmap)
$background = New-PanXuGradient -4 -4 172 322 '#194CC7' '#091540' 67
# The .NET Framework Icon.ToBitmap path assumes uncompressed DIB frames.
# Read the 256px PNG directly from the same ICO embedded in the executable.
$ico = [IO.File]::ReadAllBytes((Join-Path $PSScriptRoot '..\assets\panxu.ico'))
$frame = $null
for ($i = 0; $i -lt [BitConverter]::ToUInt16($ico, 4); $i++) {
    $entry = 6 + $i * 16
    if ($ico[$entry] -eq 0 -and $ico[$entry + 1] -eq 0) {
        $frame = [IO.MemoryStream]::new($ico, [BitConverter]::ToInt32($ico, $entry + 12),
            [BitConverter]::ToInt32($ico, $entry + 8), $false)
        break
    }
}
if ($null -eq $frame) { throw 'No 256px PanXu frame' }
$art = [Bitmap]::new($frame)
$line = [Pen]::new([Color]::FromArgb(42, 182, 222, 255), 0.65)
$edge = [Pen]::new([Color]::FromArgb(140, 247, 253, 255), 0.85)
$shadow = [SolidBrush]::new([Color]::FromArgb(10, 1, 4, 44))
$signal = [SolidBrush]::new([ColorTranslator]::FromHtml('#52F1D4'))
$reflection = [SolidBrush]::new([Color]::FromArgb(5, 24, 57, 174))
try {
    $canvas.SmoothingMode = [SmoothingMode]::AntiAlias
    $canvas.ScaleTransform(2, 2)
    $canvas.FillRectangle($background, 0, 0, 164, 314)
    foreach ($radius in @(78, 101, 124, 147, 170)) {
        $canvas.DrawEllipse($line, (82 - $radius), (150 - $radius), (2 * $radius), (2 * $radius))
    }
    foreach ($point in @(@(23, 66), @(129, 34), @(136, 233), @(44, 267))) {
        $canvas.FillEllipse($signal, $point[0], $point[1], 3, 3)
    }
    for ($i = 0; $i -lt 12; $i++) {
        $canvas.FillEllipse($shadow, (19 + 3 * $i), (207 + $i), (126 - 6 * $i), (49 - 2 * $i))
    }
    foreach ($level in @(1, 0)) {
        $offset = 52 + 22 * $level
        $side = New-PanXuGradient 12 130 141 118 '#A7C6FF' '#3456BA' 6
        $face = if ($level -eq 0) { New-PanXuGradient 13 134 138 80 '#FFFFFF' '#9BCCFF' 66 }
                else { New-PanXuGradient 13 134 138 116 '#36F1DB' '#237BE3' 40 }
        try {
            for ($depth = 12; $depth -ge 0; $depth--) {
                $plate = New-PanXuPlate ($offset + $depth)
                try {
                    if ($depth) { $canvas.FillPath($side, $plate) }
                    else {
                        $canvas.FillPath($face, $plate)
                        $canvas.DrawPath($edge, $plate)
                    }
                } finally { $plate.Dispose() }
            }
            $canvas.FillEllipse($signal, 119, (141 + $offset), 4, 4)
            $canvas.FillEllipse([Brushes]::AliceBlue, 127, (137 + $offset), 4, 4)
        } finally { $side.Dispose(); $face.Dispose() }
    }
    for ($i = 0; $i -lt 20; $i++) {
        $canvas.FillEllipse($reflection, (40 + 1.5 * $i), (161 + 0.5 * $i), (84 - 3 * $i), (26 - $i))
    }
    $canvas.InterpolationMode = [InterpolationMode]::HighQualityBicubic
    $canvas.PixelOffsetMode = [PixelOffsetMode]::HighQuality
    $canvas.DrawImage($art, 32, 55, 100, 100)
    $stream = [IO.File]::Open($Destination, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
    try { $bitmap.Save($stream, [Imaging.ImageFormat]::Bmp) }
    finally { $stream.Dispose() }
} finally {
    foreach ($part in @($background, $line, $edge, $shadow, $signal, $reflection, $canvas, $bitmap, $art, $frame)) { $part.Dispose() }
}
