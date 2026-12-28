param([string]$ToolRoot = 'D:\Program Files\Android')

$ErrorActionPreference = 'Stop'
$toolDirectory = (Resolve-Path -LiteralPath $ToolRoot).Path
$env:JAVA_HOME = Join-Path $toolDirectory 'jdk-17'
$env:ANDROID_HOME = Join-Path $toolDirectory 'sdk'
$env:ANDROID_USER_HOME = Join-Path $toolDirectory 'sdk-user'
$env:GRADLE_USER_HOME = Join-Path $toolDirectory 'gradle-cache'
$env:TEMP = Join-Path $toolDirectory 'build-temp'
$env:TMP = $env:TEMP
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null

& "$PSScriptRoot\gradlew.bat" -p $PSScriptRoot --no-daemon --console=plain :app:assembleRelease
if ($LASTEXITCODE -ne 0) { throw 'Android release build failed.' }

$apk = Join-Path $PSScriptRoot 'app\build\outputs\apk\release\app-release.apk'
$verifier = Join-Path $env:ANDROID_HOME 'build-tools\36.0.0\apksigner.bat'
& $verifier verify --verbose --print-certs $apk
if ($LASTEXITCODE -ne 0) { throw 'Android release signature verification failed.' }

$metadataPath = Join-Path $PSScriptRoot 'app\build\outputs\apk\release\output-metadata.json'
$metadata = (Get-Content -Raw -LiteralPath $metadataPath | ConvertFrom-Json).elements[0]
$releaseDirectory = Join-Path (Split-Path $PSScriptRoot) 'data\android-private\releases'
New-Item -ItemType Directory -Force -Path $releaseDirectory | Out-Null
$releaseName = "investment-research-$($metadata.versionName)-$($metadata.versionCode).apk"
$release = Join-Path $releaseDirectory $releaseName
if (Test-Path -LiteralPath $release) {
    if ((Get-FileHash -LiteralPath $release).Hash -ne (Get-FileHash -LiteralPath $apk).Hash) {
        throw "A different APK already uses versionCode $($metadata.versionCode). Increment versionCode."
    }
} else {
    Copy-Item -LiteralPath $apk -Destination $release
}
Get-FileHash -Algorithm SHA256 -LiteralPath $release | Format-List Path, Hash
