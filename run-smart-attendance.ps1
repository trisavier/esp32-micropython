param(
    [switch]$NoResetDevice,
    [switch]$FlashFirmware
)

$ErrorActionPreference = "Continue"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $ProjectRoot

$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$LogRoot = Join-Path $ProjectRoot "run_logs"
$NetworkStatePath = Join-Path $LogRoot "firmware-network-ip.txt"
New-Item -ItemType Directory -Force -Path $LogRoot | Out-Null

# Prevent two double-clicks or two terminals from starting duplicate services.
$startupMutex = New-Object System.Threading.Mutex($false, "Global\SmartAttendanceLauncher")
if (-not $startupMutex.WaitOne(0)) {
    Write-Warning "He thong dang duoc khoi dong boi mot cua so khac; bo qua lan chay trung lap."
    exit 0
}

function Test-ListeningPort([int]$Port) {
    return $null -ne (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Wait-HttpHealth([string]$Url, [int]$TimeoutSeconds = 20) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        try {
            $response = Invoke-RestMethod -Uri $Url -TimeoutSec 2
            if ($response.success -eq $true -or $response.status -eq "ok") {
                return $true
            }
        } catch { }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    return $false
}

function Wait-DeviceOnline([string]$DeviceId, [int]$TimeoutSeconds = 30) {
    $url = "http://127.0.0.1:8000/api/v1/devices/$DeviceId/mqtt-status"
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        try {
            $response = Invoke-RestMethod -Uri $url -TimeoutSec 2
            $data = $response.data
            if ($response.success -eq $true -and $data.status -eq "ONLINE" -and $data.stale -ne $true) {
                Write-Host "[OK] ESP32 MQTT: ONLINE"
                return $true
            }
        } catch { }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)
    $wifiText = @(netsh wlan show interfaces 2>$null)
    $wifiConnected = $wifiText | Where-Object { $_ -match '^\s*State\s*:\s*connected\s*$' }
    if (-not $wifiConnected) {
        Write-Warning "Wi-Fi may tinh da ngat trong luc cho ESP32. Kiem tra hotspot va ket noi lai truoc khi reset ESP32."
    } else {
        Write-Warning "ESP32 chua ONLINE sau $TimeoutSeconds giay. Wi-Fi may tinh van ket noi; kiem tra IP ESP32 va log serial."
    }
    return $false
}

function Test-WindowsMobileHotspotActive {
    $hotspotIp = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -eq "192.168.137.1" } |
        Select-Object -First 1
    return $null -ne $hotspotIp
}

function Get-SecretsValue([string]$Key) {
    $secretsPath = Join-Path $ProjectRoot "firmware\secrets.py"
    if (-not (Test-Path -LiteralPath $secretsPath)) { return $null }
    $pattern = '^\s*' + [regex]::Escape($Key) + '\s*=\s*["'']([^"'']+)["'']'
    foreach ($line in Get-Content -LiteralPath $secretsPath -ErrorAction SilentlyContinue) {
        if ($line -match $pattern) {
            return $Matches[1]
        }
    }
    return $null
}

function Ensure-WifiConnection {
    $ssid = Get-SecretsValue "WIFI_SSID"
    if (-not $ssid) { return $false }

    $configuredHost = Get-SecretsValue "MQTT_HOST"
    $hotspotActive = Test-WindowsMobileHotspotActive
    if ($configuredHost -eq "192.168.137.1") {
        if ($hotspotActive) {
            Write-Host "[OK] Windows Mobile Hotspot: 192.168.137.1 (SSID: $ssid)"
            return $true
        }
        Write-Warning "firmware/secrets.py dang dung Mobile Hotspot (192.168.137.1) nhung Windows Mobile Hotspot chua bat. Hay bat Mobile Hotspot (bang tan 2.4 GHz) roi chay lai."
        return $false
    }

    $wifiAdapter = Get-NetAdapter -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match 'Wi-?Fi|WLAN' } |
        Select-Object -First 1
    if (-not $wifiAdapter) { return $false }

    function Get-CurrentWifiSsid([string]$InterfaceAlias) {
        $netshText = @(netsh wlan show interfaces 2>$null)
        $inInterface = $false
        foreach ($line in $netshText) {
            if ($line -match '^\s*Name\s*:\s*(.+)$') {
                $inInterface = ($Matches[1].Trim() -eq $InterfaceAlias)
                continue
            }
            if ($inInterface -and $line -match '^\s*SSID\s*:\s*(.+)$') {
                return $Matches[1].Trim()
            }
        }
        return $null
    }

    $connected = Get-NetConnectionProfile -InterfaceAlias $wifiAdapter.Name -ErrorAction SilentlyContinue
    $currentSsid = Get-CurrentWifiSsid $wifiAdapter.Name
    # Windows may name the network profile "xxx.xxx 5" while the actual SSID
    # remains "xxx.xxx". Use netsh's live SSID as the source of truth.
    if ($wifiAdapter.Status -eq 'Up' -and ($currentSsid -eq $ssid -or $connected.Name -eq $ssid)) {
        return $true
    }

    Write-Host "[RUN] Dang ket noi Wi-Fi da luu cho ESP32..."
    & netsh wlan connect name="$ssid" interface="$($wifiAdapter.Name)" | Out-Null
    $deadline = (Get-Date).AddSeconds(20)
    do {
        Start-Sleep -Milliseconds 500
        $connected = Get-NetConnectionProfile -InterfaceAlias $wifiAdapter.Name -ErrorAction SilentlyContinue
        $currentSsid = Get-CurrentWifiSsid $wifiAdapter.Name
        if ($currentSsid -eq $ssid -or $connected.Name -eq $ssid) {
            Write-Host "[OK] Wi-Fi: $ssid"
            return $true
        }
    } while ((Get-Date) -lt $deadline)

    if ($hotspotActive) {
        Write-Host "[OK] Phat hien Windows Mobile Hotspot (192.168.137.1) cho SSID '$ssid'; bo qua ket noi Wi-Fi client."
        return $true
    }
    Write-Warning "Chua ket noi duoc Wi-Fi '$ssid'. ESP32 se chua the lien lac voi may chu."
    return $false
}

function Resolve-Esp32Port {
    $configured = $env:ESP32_PORT
    if ($configured -and $configured -match '^COM\d+$') {
        return $configured
    }

    $serialPorts = @(Get-CimInstance Win32_SerialPort -ErrorAction SilentlyContinue)
    # Prefer the known ESP32 port, then accept only USB/UART-style devices.
    # Never fall back to Bluetooth serial ports: mpremote can hang on them.
    $preferred = $serialPorts | Where-Object {
        $_.DeviceID -eq "COM19"
    } | Select-Object -First 1
    if (-not $preferred) {
        $preferred = $serialPorts | Where-Object {
            $_.Name -match "USB|CP210|CH340|CH343|UART|ESP32|JTAG" -and
            $_.Name -notmatch "Bluetooth"
        } | Select-Object -First 1
    }
    if ($preferred) {
        return $preferred.DeviceID
    }

    # CH343/USB-JTAG devices may appear only through PnP inventory on Windows.
    $pnpPreferred = Get-CimInstance Win32_PnPEntity -ErrorAction SilentlyContinue |
        Where-Object {
            $_.Name -match '\(COM\d+\)' -and
            $_.Name -match 'USB|CH340|CH343|CP210|ESP32|JTAG' -and
            $_.Name -notmatch 'Bluetooth'
        } | Select-Object -First 1
    if ($pnpPreferred -and $pnpPreferred.Name -match '\((COM\d+)\)') {
        return $Matches[1]
    }

    # Some USB-UART drivers do not expose Win32_SerialPort; use .NET as fallback.
    $dotNetPorts = @([System.IO.Ports.SerialPort]::GetPortNames())
    if ($dotNetPorts -contains "COM19") {
        return "COM19"
    }
    return $null
}

function Sync-FirmwareNetwork {
    $secretsPath = Join-Path $ProjectRoot "firmware\secrets.py"
    if (-not (Test-Path -LiteralPath $secretsPath)) {
        Write-Warning "Khong tim thay firmware/secrets.py; bo qua dong bo IP."
        return $false
    }

    $configuredHost = Get-SecretsValue "MQTT_HOST"
    if ($configuredHost -eq "192.168.137.1" -and (Test-WindowsMobileHotspotActive)) {
        $addresses = @("192.168.137.1")
    } else {
        $addresses = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            Where-Object {
                $_.IPAddress -notmatch '^(127|169\.254)\.' -and
                $_.InterfaceAlias -match 'Wi-?Fi|WLAN'
            } |
            Select-Object -ExpandProperty IPAddress)
    }
    if (-not $addresses) {
        $addresses = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            Where-Object {
                $_.IPAddress -notmatch '^(127|169\.254|172\.(1[6-9]|2\d|3[01]))\.' -and
                $_.InterfaceAlias -notmatch 'vEthernet|Virtual|Loopback'
            } |
            Select-Object -ExpandProperty IPAddress)
    }
    if (-not $addresses) {
        Write-Warning "Khong tim thay IPv4 LAN; giu nguyen cau hinh firmware."
        return $false
    }

    $serverIp = $addresses[0]
    $lines = Get-Content -LiteralPath $secretsPath
    $updated = foreach ($line in $lines) {
        if ($line -match '^\s*SERVER_URL\s*=') {
            'SERVER_URL = "http://' + $serverIp + ':8000/api/v1/faces/recognize"'
        } elseif ($line -match '^\s*MQTT_HOST\s*=') {
            'MQTT_HOST = "' + $serverIp + '"'
        } else {
            $line
        }
    }

    $oldText = [string]::Join("`n", [string[]]$lines)
    $newText = [string]::Join("`n", [string[]]$updated)
    if ($oldText -eq $newText) {
        Write-Host "[OK] Firmware network IP: $serverIp"
        return $false
    }

    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($secretsPath, [string[]]$updated, $utf8NoBom)
    Write-Host "[RUN] Firmware IP updated: $serverIp"
    return $true
}

if (-not (Test-Path -LiteralPath $Python)) {
    Write-Error "Khong tim thay Python venv: $Python"
    exit 1
}

Write-Host "[RUN] Project: $ProjectRoot"

if (-not (Test-ListeningPort 1883)) {
    $mosquitto = Get-Command mosquitto.exe -ErrorAction SilentlyContinue
    if ($mosquitto) {
        Start-Process -FilePath $mosquitto.Source -ArgumentList @("-v") `
            -WorkingDirectory $ProjectRoot `
            -RedirectStandardOutput (Join-Path $LogRoot "mosquitto.out.log") `
            -RedirectStandardError (Join-Path $LogRoot "mosquitto.err.log") `
            -WindowStyle Hidden | Out-Null
        Write-Host "[RUN] Dang khoi dong Mosquitto..."
    } else {
        Write-Warning "Khong tim thay mosquitto.exe; MQTT co the chua san sang."
    }
}

if (-not (Test-ListeningPort 8000)) {
    Start-Process -FilePath $Python `
        -ArgumentList @("-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000") `
        -WorkingDirectory $ProjectRoot `
        -RedirectStandardOutput (Join-Path $LogRoot "fastapi.out.log") `
        -RedirectStandardError (Join-Path $LogRoot "fastapi.err.log") `
        -WindowStyle Hidden | Out-Null
    Write-Host "[RUN] Dang khoi dong FastAPI..."
}

if (-not (Test-ListeningPort 1880)) {
    $nodeRed = Get-Command node-red.cmd -ErrorAction SilentlyContinue
    if ($nodeRed) {
        Start-Process -FilePath $nodeRed.Source `
            -WorkingDirectory $ProjectRoot `
            -RedirectStandardOutput (Join-Path $LogRoot "nodered.out.log") `
            -RedirectStandardError (Join-Path $LogRoot "nodered.err.log") `
            -WindowStyle Hidden | Out-Null
        Write-Host "[RUN] Dang khoi dong Node-RED..."
    } else {
        Write-Warning "Khong tim thay node-red.cmd; dashboard chua san sang."
    }
}

if (Wait-HttpHealth "http://127.0.0.1:8000/api/v1/health" 25) {
    Write-Host "[OK] FastAPI: http://127.0.0.1:8000"
} else {
    Write-Warning "FastAPI chua tra health OK. Xem run_logs\fastapi.err.log"
}

$wifiReady = Ensure-WifiConnection
$networkChanged = if ($wifiReady) { Sync-FirmwareNetwork } else { $false }
$devicePort = Resolve-Esp32Port
if (-not $wifiReady) {
    Write-Warning "Bo qua dong bo IP va reset ESP32 vi may tinh chua ket noi Wi-Fi cua thiet bi. FastAPI/Node-RED van chay."
} elseif (-not $devicePort) {
    Write-Warning "Chua tim thay cong USB-UART ESP32 (uu tien COM19). Khong dung cong Bluetooth de nap firmware."
} else {
    Write-Host "[OK] ESP32 serial: $devicePort"

    # If the marker is missing or points at another host, retry the upload.
    # This recovers from a run interrupted after secrets.py was edited.
    $configuredFirmwareIp = $null
    foreach ($line in Get-Content -LiteralPath (Join-Path $ProjectRoot "firmware\secrets.py")) {
        if ($line -match '^\s*MQTT_HOST\s*=\s*["'']([^"'']+)["'']') {
            $configuredFirmwareIp = $Matches[1]
            break
        }
    }
    $savedFirmwareIp = if (Test-Path -LiteralPath $NetworkStatePath) {
        (Get-Content -LiteralPath $NetworkStatePath -Raw).Trim()
    } else {
        $null
    }
    $flashMarkerMismatch = (-not $savedFirmwareIp) -or ($savedFirmwareIp -ne $configuredFirmwareIp)
    $flashRequired = $FlashFirmware -or $networkChanged -or $flashMarkerMismatch
    if ($networkChanged -and -not $FlashFirmware) {
        Write-Host "[RUN] Network IP changed; updating ESP32 network settings only..."
    } elseif ($flashMarkerMismatch -and -not $FlashFirmware) {
        Write-Host "[RUN] Firmware network marker missing or stale; updating network settings..."
    }

    if ($flashRequired) {
        $firmwareFiles = if ($FlashFirmware) {
            @(
                "hardware_config.py", "fingerprint.py", "mqtt_client.py",
                "door_lock.py", "pca9685_servo.py", "pca9685_status_leds.py",
                "status_led.py", "tft_display.py",
                "camera_handler.py", "face_button.py", "wifi_manager.py",
                "main.py", "secrets.py"
            )
        } else {
            @("secrets.py")
        }
        foreach ($file in $firmwareFiles) {
            $source = Join-Path $ProjectRoot "firmware\$file"
            if (Test-Path -LiteralPath $source) {
                & $Python -m mpremote connect $devicePort fs cp $source ":$file"
                if ($LASTEXITCODE -ne 0) {
                    Write-Warning "Nap that bai: $file"
                    exit 1
                }
            }
        }
        $currentFirmwareIp = $null
        foreach ($line in Get-Content -LiteralPath (Join-Path $ProjectRoot "firmware\secrets.py")) {
            if ($line -match '^\s*MQTT_HOST\s*=\s*["'']([^"'']+)["'']') {
                $currentFirmwareIp = $Matches[1]
                break
            }
        }
        if ($currentFirmwareIp) {
            [System.IO.File]::WriteAllText($NetworkStatePath, $currentFirmwareIp)
        }
        if ($FlashFirmware) {
            Write-Host "[OK] Da nap toan bo firmware vao $devicePort"
        } else {
            Write-Host "[OK] Da cap nhat mang cho ESP32 tren $devicePort"
        }
    }

    if (-not $NoResetDevice) {
        & $Python -m mpremote connect $devicePort reset
        if ($LASTEXITCODE -eq 0) {
            Write-Host "[OK] Da reset ESP32; firmware se tu khoi dong main.py"
            # Camera/TFT initialization can take longer after a cold reset;
            # allow a full minute before reporting a genuine offline state.
            [void](Wait-DeviceOnline "esp32-s3-cam-01" 60)
        } else {
            Write-Warning "Khong reset duoc ESP32. Kiem tra Thonny/serial monitor co dang giu COM hay khong."
        }
    } else {
        [void](Wait-DeviceOnline "esp32-s3-cam-01" 10)
    }
}

Write-Host "[RUN] Dashboard: http://127.0.0.1:1880/dashboard/smart-attendance"
Write-Host "[RUN] Nhat ky: $LogRoot"
