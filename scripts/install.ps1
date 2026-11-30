param([string]$Version = 'latest')
$ErrorActionPreference = 'Stop'
$repo = 'DOVEPCDIABLE/wc-light'
if ($Version -eq 'latest') {
    $Version = (Invoke-RestMethod "https://api.github.com/repos/$repo/releases/latest").tag_name
}
if ($Version -notmatch '^v\d+\.\d+\.\d+([.-][A-Za-z0-9.-]+)?$') { throw 'Invalid release version.' }
$asset = "web-copy-lite-$($Version.Substring(1))-windows-x86_64-portable.zip"
$base = "https://github.com/$repo/releases/download/$Version"
$temp = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $temp | Out-Null
try {
    Invoke-WebRequest "$base/$asset" -OutFile (Join-Path $temp $asset) -UseBasicParsing
    Invoke-WebRequest "$base/SHA256SUMS.txt" -OutFile (Join-Path $temp 'SHA256SUMS.txt') -UseBasicParsing
    $line = Get-Content (Join-Path $temp 'SHA256SUMS.txt') | Where-Object { $_ -match ('  ' + [regex]::Escape($asset) + '$') }
    if (@($line).Count -ne 1) { throw 'Release checksum missing or ambiguous.' }
    $expected = ($line -split '\s+')[0]
    $actual = (Get-FileHash (Join-Path $temp $asset) -Algorithm SHA256).Hash
    if ($expected -notmatch '^[a-fA-F0-9]{64}$' -or $actual -ne $expected) { throw 'Checksum verification failed.' }
    Expand-Archive (Join-Path $temp $asset) (Join-Path $temp 'extracted')
    $destination = if ($env:WCL_INSTALL_DIR) { $env:WCL_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs\Web Copy Lite' }
    New-Item -ItemType Directory -Path $destination -Force | Out-Null
    foreach ($file in @('WebCopyLite.exe', 'webcopy.exe')) {
        Copy-Item (Join-Path $temp "extracted\$file") (Join-Path $destination $file) -Force
    }
    $userPath = [string][Environment]::GetEnvironmentVariable('Path', 'User')
    if (($userPath -split ';') -notcontains $destination) {
        [Environment]::SetEnvironmentVariable('Path', (($userPath.TrimEnd(';') + ';' + $destination).TrimStart(';')), 'User')
    }
    $shortcutPath = Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs\Web Copy Lite.lnk'
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcutPath)
    $shortcut.TargetPath = Join-Path $destination 'WebCopyLite.exe'
    $shortcut.Save()
    Write-Host "Installed in $destination. Open a new terminal and run: webcopy --serve"
} finally {
    Remove-Item $temp -Recurse -Force
}
