$ErrorActionPreference = "Stop"

$uri = "https://temperature.kallej.com/api/readings"
$deviceId = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
$sensorName = "external-test"

$secureToken = $null
$token = $null
$ptr = [IntPtr]::Zero

try {
    $health = Invoke-RestMethod `
        -Uri "https://temperature.kallej.com/api/health" `
        -TimeoutSec 10
    if ($health.status -ne "ok") {
        throw "The API health check did not return status 'ok'."
    }

    $secureToken = Read-Host "Enter the Vultr API_TOKEN" -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureToken)
    $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
    $ptr = [IntPtr]::Zero

    $temperature = [Math]::Round((Get-Random -Minimum 150 -Maximum 301) / 10.0, 1)
    $batteryVoltage = [Math]::Round((Get-Random -Minimum 340 -Maximum 421) / 100.0, 2)
    $temperatureText = $temperature.ToString(
        "F1",
        [Globalization.CultureInfo]::InvariantCulture
    )
    $batteryText = $batteryVoltage.ToString(
        "F2",
        [Globalization.CultureInfo]::InvariantCulture
    )

    $body = @{
        event_id        = [guid]::NewGuid().ToString()
        device_id       = $deviceId
        sensor_name     = $sensorName
        temperature_c   = $temperature
        battery_voltage = $batteryVoltage
        status          = "ok"
        message         = "DS18B20: $temperatureText C; Battery: $batteryText V"
    } | ConvertTo-Json -Compress

    $response = Invoke-RestMethod `
        -Uri $uri `
        -Method Post `
        -Headers @{ Authorization = "Bearer $token" } `
        -ContentType "application/json" `
        -Body $body `
        -TimeoutSec 10

    Write-Host "Reading accepted: ID $($response.id)"
    Write-Host "Temperature: $temperatureText C; Battery: $batteryText V"
    Write-Host "Received at: $($response.received_at)"
} finally {
    if ($ptr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
    }
    if ($null -ne $secureToken) {
        $secureToken.Dispose()
    }
    Remove-Variable token, secureToken, ptr, body -ErrorAction SilentlyContinue
}
