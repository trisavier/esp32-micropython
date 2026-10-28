param(
    [string]$BrokerHost = "192.x.x.x",
    [int]$BrokerPort = 1883,
    [string]$Topic = "esp32/access/+/users"
)

$ErrorActionPreference = "Stop"
$targetPath = Join-Path -Path $PSScriptRoot -ChildPath "users.json"
$temporaryPath = Join-Path -Path $PSScriptRoot -ChildPath "users.json.sync.tmp"
$utf8WithoutBom = New-Object System.Text.UTF8Encoding($false)

if (-not (Get-Command mosquitto_sub -ErrorAction SilentlyContinue)) {
    throw "Khong tim thay mosquitto_sub. Hay cai Mosquitto client va them vao PATH."
}

Write-Host "Dang cho snapshot MQTT: $Topic"
Write-Host "File dich: $targetPath"
Write-Host "Nhan Ctrl+C de dung."

& mosquitto_sub -h $BrokerHost -p $BrokerPort -t $Topic | ForEach-Object {
    try {
        $parsed = $_ | ConvertFrom-Json
        $prettyJson = $parsed | ConvertTo-Json -Depth 10
        [System.IO.File]::WriteAllText(
            $temporaryPath,
            $prettyJson + [Environment]::NewLine,
            $utf8WithoutBom
        )
        Move-Item -LiteralPath $temporaryPath -Destination $targetPath -Force
        Write-Host ("[{0}] Da cap nhat users.json" -f (Get-Date -Format "HH:mm:ss"))
    }
    catch {
        Write-Warning ("Bo qua payload MQTT khong hop le: " + $_.Exception.Message)
    }
}

