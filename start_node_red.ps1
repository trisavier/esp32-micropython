param(
    [string]$BrokerHost = "192.x.x.x",
    [int]$BrokerPort = 1883,
    [int]$WebPort = 1880
)

$ErrorActionPreference = "Stop"
$projectDirectory = $PSScriptRoot
$nodeRedDirectory = Join-Path $projectDirectory "node_red"

if (-not (Get-Command node-red -ErrorAction SilentlyContinue)) {
    throw "Khong tim thay Node-RED. Cai bang: npm install -g --unsafe-perm node-red"
}

$env:MQTT_HOST = $BrokerHost
$env:MQTT_PORT = [string]$BrokerPort
$env:PORT = [string]$WebPort

Write-Host "Node-RED: http://localhost:$WebPort/ui"
Write-Host "Flow editor: http://localhost:$WebPort/red"
Write-Host "MQTT broker: ${BrokerHost}:$BrokerPort"

& node-red `
    --userDir $nodeRedDirectory `
    --settings (Join-Path $nodeRedDirectory "settings.js") `
    --flowFile "flows.json"
