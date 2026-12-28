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
$background = New-PanXuGradient -4 -4 172 322 '#345CE1' '#101F59' 67
$line = [Pen]::new([Color]::FromArgb(42, 182, 222, 255), 0.65)
$edge = [Pen]::new([Color]::FromArgb(140, 247, 253, 255), 0.85)
$shadow = [SolidBrush]::new([Color]::FromArgb(48, 9, 19, 61))
$signal = [SolidBrush]::new([ColorTranslator]::FromHtml('#52F1D4'))
$mark = [Pen]::new([ColorTranslator]::FromHtml('#315FDA'), 6.4)
$mark.StartCap = $mark.EndCap = [LineCap]::Round
try {
    $canvas.SmoothingMode = [SmoothingMode]::AntiAlias
    $canvas.ScaleTransform(2, 2)
    $canvas.FillRectangle($background, 0, 0, 164, 314)
    foreach ($radius in @(76, 98, 120, 142, 164)) {
        $canvas.DrawEllipse($line, (82 - $radius), (150 - $radius), (2 * $radius), (2 * $radius))
    }
    foreach ($point in @(@(26, 69), @(131, 56), @(112, 244), @(40, 232))) {
        $canvas.FillEllipse($signal, $point[0], $point[1], 3, 3)
    }
    $canvas.FillEllipse($shadow, 25, 189, 115, 32)
    foreach ($level in @(2, 1, 0)) {
        $offset = 25 * $level
        $side = New-PanXuGradient 12 80 141 155 '#A7C6FF' '#3456BA' 6
        $face = if ($level -eq 0) { New-PanXuGradient 13 80 138 80 '#FFFFFF' '#BED9FF' 66 }
                else { New-PanXuGradient 13 80 138 140 '#C3E2FF' '#7599EC' 40 }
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
    $canvas.DrawLine($mark, 77, 104, 112, 122)
    $canvas.DrawLine($mark, 64, 111, 89, 124)
    $canvas.DrawLine($mark, 51, 118, 66, 126)
    $stream = [IO.File]::Open($Destination, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
    try { $bitmap.Save($stream, [Imaging.ImageFormat]::Bmp) }
    finally { $stream.Dispose() }
} finally {
    foreach ($part in @($background, $line, $edge, $shadow, $signal, $mark, $canvas, $bitmap)) { $part.Dispose() }
}
