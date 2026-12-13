param(
    [string]$Project = (Join-Path (Split-Path -Parent $PSScriptRoot) 'decoded'),
    [string]$Output = (Join-Path (Split-Path -Parent $PSScriptRoot) 'build\CRICFy-Preview-unsigned.apk'),
    [switch]$Sign,
    [switch]$UsePreviewSignerPin,
    [string]$SignedOutput = (Join-Path (Split-Path -Parent $PSScriptRoot) 'build\CRICFy-Preview.apk'),
    [string]$OriginalApk = (Join-Path (Split-Path -Parent $PSScriptRoot) 'CRICFy_v7.3.apk')
)
. (Join-Path $PSScriptRoot 'Tools.ps1')
if (-not (Test-Path -LiteralPath (Join-Path $Project 'apktool.yml'))) {
    throw "Apktool project not found: $Project"
}
if (-not (Test-Path -LiteralPath $OriginalApk -PathType Leaf)) {
    throw "Original APK required to restore protected DEX files: $OriginalApk"
}
$outputPath = [System.IO.Path]::GetFullPath($Output)
$originalPath = [System.IO.Path]::GetFullPath($OriginalApk)
if ($outputPath -eq $originalPath) {
    throw 'Choose an output path other than the original APK.'
}
New-Item -ItemType Directory -Path (Split-Path -Parent $outputPath) -Force | Out-Null
if ($UsePreviewSignerPin) {
    & (Join-Path $PSScriptRoot 'Apply-Native-Signer.ps1') -Project $Project
} else {
    & (Join-Path $PSScriptRoot 'Restore-Vendor-Native.ps1') -Project $Project
}
try {
    & $java @javaOptions -jar $apktool b $Project -p $framework -o $outputPath
    if ($LASTEXITCODE -ne 0) { throw "Apktool build failed with exit code $LASTEXITCODE" }

    # Restore the vendor DEX byte-for-byte after resource rebuilding. Do not decode,
    # rewrite, or reassemble these protected DEX files.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $sourceZip = [IO.Compression.ZipFile]::OpenRead($OriginalApk)
    $targetZip = [IO.Compression.ZipFile]::Open($outputPath,[IO.Compression.ZipArchiveMode]::Update)
    try {
        $dexEntries = @($sourceZip.Entries | Where-Object { $_.FullName -match '^classes([0-9]+)?\.dex$' })
        if ($dexEntries.Count -eq 0) { throw 'No original classes*.dex entries found in source APK.' }
        foreach ($sourceEntry in $dexEntries) {
            $existing = $targetZip.GetEntry($sourceEntry.FullName)
            if ($null -ne $existing) { $existing.Delete() }
            $newEntry = $targetZip.CreateEntry($sourceEntry.FullName,[IO.Compression.CompressionLevel]::NoCompression)
            $sourceStream = $sourceEntry.Open()
            $targetStream = $newEntry.Open()
            try { $sourceStream.CopyTo($targetStream) }
            finally { $targetStream.Dispose(); $sourceStream.Dispose() }
            Write-Host "Restored original DEX unchanged: $($sourceEntry.FullName) ($($sourceEntry.Length) bytes)"
        }
    } finally {
        $targetZip.Dispose()
        $sourceZip.Dispose()
    }
    Write-Host "Built resource APK and restored original DEX: $outputPath"

    if ($Sign) {
        & (Join-Path $PSScriptRoot 'Sign-Apk.ps1') -Apk $outputPath -Output $SignedOutput
    } else {
        Write-Host 'Sign the rebuilt APK before installing it on Android.'
    }
} finally {
    if ($UsePreviewSignerPin) {
        & (Join-Path $PSScriptRoot 'Restore-Vendor-Native.ps1') -Project $Project
    }
}
