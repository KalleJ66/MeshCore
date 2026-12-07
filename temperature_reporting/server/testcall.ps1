$ErrorActionPreference = "Stop"

$uri = "https://temperature.kallej.com/api/readings"
$deviceId = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
$duration = [TimeSpan]::FromMinutes(5)
$delayMilliseconds = 500
$requestTimeoutSeconds = 5

$attempts = 0
$succeeded = 0
$failed = 0
$consecutiveFailures = 0
$watch = [Diagnostics.Stopwatch]::new()
$secure = $null
$token = $null
$ptr = [IntPtr]::Zero

try {
    $health = Invoke-RestMethod `
        -Uri "https://temperature.kallej.com/api/health" `
        -TimeoutSec $requestTimeoutSeconds
    if ($health.status -ne "ok") {
        throw "The API health check did not return status 'ok'."
    }

    $secure = Read-Host "Enter the Vultr API_TOKEN" -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
    $ptr = [IntPtr]::Zero

    $watch.Start()
    Write-Host "Starting 5-minute test, capped at 2 sequential requests per second."
    Write-Host "This will create up to 600 permanent 'external-stress-test' readings."

    while ($watch.Elapsed -lt $duration) {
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
            sensor_name     = "external-stress-test"
            temperature_c   = $temperature
            battery_voltage = $batteryVoltage
            status          = "ok"
            message         = "DS18B20: $temperatureText C; Battery: $batteryText V"
        } | ConvertTo-Json -Compress

        $attempts++
        try {
            $null = Invoke-RestMethod `
                -Uri $uri `
                -Method Post `
                -Headers @{ Authorization = "Bearer $token" } `
                -ContentType "application/json" `
                -Body $body `
                -TimeoutSec $requestTimeoutSeconds
            $succeeded++
            $consecutiveFailures = 0
        } catch {
            $failed++
            $consecutiveFailures++
            Write-Warning "Request $attempts failed: $($_.Exception.Message)"
            if ($consecutiveFailures -ge 3) {
                Write-Warning "Stopping after 3 consecutive request failures."
                break
            }
        }

        if (($attempts % 20) -eq 0) {
            Write-Host "$attempts attempts; $succeeded succeeded; $failed failed; $([int]$watch.Elapsed.TotalSeconds)s elapsed."
        }

        if ($watch.Elapsed -lt $duration) {
            Start-Sleep -Milliseconds $delayMilliseconds
        }
    }
} finally {
    $watch.Stop()
    if ($ptr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
    }
    if ($null -ne $secure) {
        $secure.Dispose()
    }
    Remove-Variable token, secure, ptr, body -ErrorAction SilentlyContinue
}

$requestsPerSecond = 0
if ($watch.Elapsed.TotalSeconds -gt 0) {
    $requestsPerSecond = [Math]::Round($succeeded / $watch.Elapsed.TotalSeconds, 2)
}

Write-Host ""
Write-Host "Test finished after $([int]$watch.Elapsed.TotalSeconds) seconds."
Write-Host "Attempts: $attempts; succeeded: $succeeded; failed: $failed."
Write-Host "Successful average: $requestsPerSecond requests/second."
