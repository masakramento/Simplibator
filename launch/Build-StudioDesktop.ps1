[CmdletBinding()]
param([Parameter(Mandatory = $true)][string]$OutputDirectory)

$ErrorActionPreference = 'Stop'
if (-not [System.IO.Path]::IsPathRooted($OutputDirectory) -or $OutputDirectory.StartsWith('\\')) {
    throw 'Choose an absolute local output directory outside the source and installed Studio.'
}
$directory = [System.IO.Path]::GetFullPath($OutputDirectory)
$repository = [System.IO.Directory]::GetParent($PSScriptRoot).FullName
foreach ($exclude in @($repository, 'C:\AI-Studio')) {
    if (($directory.TrimEnd('\') + '\').StartsWith(($exclude + '\'), [System.StringComparison]::OrdinalIgnoreCase)) {
        throw 'Keep builds outside the source and the installed Studio.'
    }
}
$cursor = [System.IO.DirectoryInfo]::new($directory)
while ($null -ne $cursor) {
    if ($cursor.Exists -and ($cursor.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
        throw 'Choose an output directory without links or junctions.'
    }
    $cursor = $cursor.Parent
}
$compiler = Join-Path ([Environment]::GetFolderPath([Environment+SpecialFolder]::Windows)) 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) { throw 'The Windows .NET Framework x64 compiler is missing.' }
$source = Join-Path $PSScriptRoot 'StudioLauncher.cs'
$icon = Join-Path $PSScriptRoot 'Studio.ico'
$scriptHash = (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot 'Studio.ps1') -Algorithm SHA256).Hash
$portableHash = (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot 'StudioPortable.ps1') -Algorithm SHA256).Hash
$target = Join-Path $directory 'Studio.exe'
if (Test-Path -LiteralPath $target) { throw 'Studio.exe already exists. Choose a new build directory.' }
[System.IO.Directory]::CreateDirectory($directory) | Out-Null
$pin = Join-Path $directory ('StudioScript-' + [guid]::NewGuid().ToString('N') + '.cs')
try {
    $constants = 'internal static class StudioScript { internal const string Installed = "' + $scriptHash +
        '"; internal const string Portable = "' + $portableHash + '"; }'
    [System.IO.File]::WriteAllText($pin, $constants)
    & $compiler /noconfig /nologo /target:winexe /platform:x64 /codepage:65001 /optimize+ /warnaserror+ `
        /reference:System.dll /reference:System.Core.dll /reference:System.Web.Extensions.dll `
        /reference:System.Windows.Forms.dll "/win32icon:$icon" "/out:$target" $source $pin
    if ($LASTEXITCODE -ne 0) { throw 'The Studio desktop build failed.' }
} finally {
    if (Test-Path -LiteralPath $pin) { Remove-Item -LiteralPath $pin }
}
Get-FileHash -LiteralPath $target -Algorithm SHA256
