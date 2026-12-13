param(
    [Parameter(Mandatory = $true)]
    [string]$HostIp,

    [Parameter(Mandatory = $true)]
    [string]$User,

    [int]$Port = 22,

    [string]$RemoteDir = "~/lan-nas-hub"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$ArchivePath = Join-Path $env:TEMP "lan-nas-hub-deploy.tar.gz"

Write-Host "[1/3] 打包项目文件..." -ForegroundColor Cyan
Push-Location $ProjectRoot
try {
    if (Test-Path $ArchivePath) { Remove-Item $ArchivePath -Force }
    tar -czf $ArchivePath `
        --exclude=".venv" `
        --exclude="data" `
        --exclude="__pycache__" `
        --exclude=".pytest_cache" `
        --exclude=".git" `
        app static requirements.txt Dockerfile .dockerignore docker-compose.yml README.md
} finally {
    Pop-Location
}

$SshTarget = "${User}@${HostIp}"
Write-Host "[2/3] 上传部署包到飞牛 fnOS ($SshTarget:$RemoteDir)..." -ForegroundColor Cyan
ssh -p $Port $SshTarget "mkdir -p $RemoteDir"
scp -P $Port $ArchivePath "${SshTarget}:$RemoteDir/lan-nas-hub-deploy.tar.gz"

Write-Host "[3/3] 远程解压并启动 Docker 容器..." -ForegroundColor Cyan
$RemoteCmd = @"
set -e
cd $RemoteDir
tar -xzf lan-nas-hub-deploy.tar.gz
rm -f lan-nas-hub-deploy.tar.gz
if docker compose version >/dev/null 2>&1; then
  docker compose up -d --build
else
  docker-compose up -d --build
fi
echo '=== LAN NAS Hub 已部署并启动 ==='
echo "Web 控制台: http://${HostIp}:8765"
echo "MCP 地址:   http://${HostIp}:8765/mcp"
"@

ssh -p $Port $SshTarget $RemoteCmd
Remove-Item $ArchivePath -Force -ErrorAction SilentlyContinue
