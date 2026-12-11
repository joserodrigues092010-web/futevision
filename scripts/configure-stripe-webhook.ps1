$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$stripe = Join-Path $root ".tools\stripe\stripe.exe"
$envPath = Join-Path $root ".env"

if (-not (Test-Path $stripe)) {
    throw "Stripe CLI local não encontrado."
}
if (-not (Test-Path $envPath)) {
    throw ".env não encontrado."
}

$secret = (& $stripe listen --print-secret 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $secret -notmatch '^whsec_[A-Za-z0-9]+$') {
    throw "Stripe CLI não está autenticado. Executa: .\.tools\stripe\stripe.exe login"
}

$lines = Get-Content $envPath
$found = $false
$lines = $lines | ForEach-Object {
    if ($_ -match "^STRIPE_WEBHOOK_SECRET=") {
        $found = $true
        "STRIPE_WEBHOOK_SECRET=$secret"
    } else {
        $_
    }
}
if (-not $found) {
    $lines += "STRIPE_WEBHOOK_SECRET=$secret"
}
Set-Content -Path $envPath -Value $lines -Encoding utf8
Write-Output "Webhook local configurado."
