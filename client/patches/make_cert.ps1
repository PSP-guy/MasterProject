# 生成本地 HTTPS 自签证书（CA:FALSE，仅用于本机 hosts + 443）
# 用法：powershell -File client\patches\make_cert.ps1 [-OutDir server\cert] [-Days 3650] [-UsePython]
# 优先使用 Git for Windows 自带的 openssl.exe；没有 openssl 时使用发行包内置 Python + cryptography。
param(
    [string]$OutDir = "cert",
    [int]$Days = 3650,
    [switch]$UsePython
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$repoRoot = Split-Path -Parent $root
$dir = if ([System.IO.Path]::IsPathRooted($OutDir)) { $OutDir } else { Join-Path $root $OutDir }
New-Item -ItemType Directory -Force -Path $dir | Out-Null

$key = Join-Path $dir "server.key"
$pem = Join-Path $dir "server.pem"

$openssl = "C:\Program Files\Git\usr\bin\openssl.exe"
if (-not (Test-Path -LiteralPath $openssl)) {
    $cmd = Get-Command openssl -ErrorAction SilentlyContinue
    $openssl = if ($cmd) { $cmd.Source } else { "" }
}

$usedPython = $false
if (-not $UsePython -and $openssl -and (Test-Path -LiteralPath $openssl)) {
    & $openssl req -x509 -newkey rsa:2048 -nodes `
        -keyout $key -out $pem -days $Days `
        -subj "/CN=mt.bd2.pmang.cloud/O=BD2 Local" `
        -addext "subjectAltName=DNS:mt.bd2.pmang.cloud,DNS:api.bd2.pmang.cloud,DNS:dl.bd2.pmang.cloud,DNS:localhost,IP:127.0.0.1" `
        -addext "basicConstraints=CA:FALSE" `
        -addext "keyUsage=digitalSignature,keyEncipherment" `
        -addext "extendedKeyUsage=serverAuth"
    if ($LASTEXITCODE -ne 0) { throw "openssl 生成证书失败 (exit=$LASTEXITCODE)" }
} else {
    $py = Join-Path $repoRoot "runtime\python\python.exe"
    if (-not (Test-Path -LiteralPath $py)) {
        throw "未找到 openssl.exe，也未找到内置 Python 运行时（$py）。请安装 Git for Windows 或使用完整发行包。"
    }
    $gen = Join-Path $repoRoot "server\tools\make_cert.py"
    if (-not (Test-Path -LiteralPath $gen)) { throw "缺少证书生成脚本：$gen" }
    & $py -X utf8 $gen --out-dir $dir --days $Days
    if ($LASTEXITCODE -ne 0) { throw "Python 证书生成失败 (exit=$LASTEXITCODE)" }
    $usedPython = $true
}

if (-not (Test-Path -LiteralPath $key) -or -not (Test-Path -LiteralPath $pem)) {
    throw "证书生成后未找到 server.key / server.pem：$dir"
}

Write-Host ""
Write-Host "SAN: mt.bd2.pmang.cloud / api.bd2.pmang.cloud / dl.bd2.pmang.cloud / localhost / 127.0.0.1"
if ($usedPython) { Write-Host "生成器: 内置 Python + cryptography（CA:FALSE）" } else { Write-Host "生成器: openssl（CA:FALSE）" }
Write-Host ""
Write-Host "已生成："
Write-Host "  私钥 $key"
Write-Host "  证书 $pem"
Write-Host ""
Write-Host "客户端机器上需要（当前用户 PowerShell 即可）："
Write-Host "  Import-Certificate -FilePath `"$pem`" -CertStoreLocation Cert:\CurrentUser\Root"
Write-Host "  # hosts: 127.0.0.1  mt.bd2.pmang.cloud"
Write-Host "  # 然后 python app.py --tls --port 443 --cert `"$pem`" --key `"$key`""
