# RPG Maker AI Translation System — Windows PowerShell Helper
# Chạy: .\scripts\start.ps1 [command]
#
# Ví dụ:
#   .\scripts\start.ps1 setup        → Lần đầu: build + pull model
#   .\scripts\start.ps1 translate    → Scan + dịch toàn bộ
#   .\scripts\start.ps1 scan         → Chỉ tạo glossary
#   .\scripts\start.ps1 skip-scan    → Dịch với glossary hiện có
#   .\scripts\start.ps1 new-game     → Reset glossary + dịch game mới
#   .\scripts\start.ps1 logs         → Xem log server
#   .\scripts\start.ps1 models       → Xem model đã pull
#   .\scripts\start.ps1 stop         → Dừng tất cả

param(
    [Parameter(Position = 0)]
    [ValidateSet("setup", "translate", "scan", "skip-scan", "async", "new-game", "reset", "logs", "logs-app", "models", "stop", "clean", "pull-model", "help", "")]
    [string]$Command = "help",

    [string]$Model = "llama3:8b",
    [string]$Files = ""
)

$ErrorActionPreference = "Stop"

function Write-Step($msg) { Write-Host "`n  >> $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "  ✓  $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "  !  $msg" -ForegroundColor Yellow }

function Show-Help {
    Write-Host ""
    Write-Host "  RPG Maker AI Translation System" -ForegroundColor Cyan
    Write-Host ""
    Write-Host "  USAGE: .\scripts\start.ps1 <command> [options]" -ForegroundColor White
    Write-Host ""
    Write-Host "  Commands:" -ForegroundColor White
    $cmds = @(
        @("setup",      "Lần đầu: build image + khởi động server + pull model tự động"),
        @("translate",  "Scan -> tạo glossary -> dịch toàn bộ (workflow đầy đủ)"),
        @("scan",       "Chỉ tạo Glossary (chỉnh tay trước khi dịch)"),
        @("skip-scan",  "Dịch ngay với glossary hiện có"),
        @("async",      "Dịch song song async (nhanh hơn, dùng với vLLM)"),
        @("new-game",   "Reset glossary cũ + scan mới + dịch (game mới)"),
        @("reset",      "Chỉ tạo lại glossary, chưa dịch"),
        @("logs",       "Xem log real-time của inference server"),
        @("logs-app",   "Xem log file của lần dịch gần nhất"),
        @("models",     "Xem danh sách model đã pull trong Ollama"),
        @("pull-model", "Pull model (thêm -Model ten_model, mặc định llama3:8b)"),
        @("stop",       "Dừng tất cả Docker service"),
        @("clean",      "Dừng + xóa container (giữ model và data)")
    )
    foreach ($c in $cmds) {
        Write-Host ("    {0,-16} {1}" -f $c[0], $c[1]) -ForegroundColor Gray
    }
    Write-Host ""
    Write-Host "  Options:" -ForegroundColor White
    Write-Host "    -Model <name>   Tên model khi dùng pull-model (mặc định: llama3:8b)" -ForegroundColor Gray
    Write-Host "    -Files <names>  Tên file cụ thể khi dịch, cách nhau bằng dấu phẩy" -ForegroundColor Gray
    Write-Host ""
}

function Invoke-Setup {
    Write-Step "Bước 1/3 — Kiểm tra Docker..."
    docker info > $null 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Warn "Docker chưa chạy. Hãy khởi động Docker Desktop trước."
        exit 1
    }
    Write-Ok "Docker đang chạy."

    Write-Step "Bước 2/3 — Build translator image..."
    docker compose build translator-app
    if ($LASTEXITCODE -ne 0) { Write-Warn "Build thất bại."; exit 1 }
    Write-Ok "Build xong."

    Write-Step "Bước 3/3 — Khởi động server và pull model tự động..."
    docker compose up inference-server ollama-init -d
    Write-Host "  Đợi model pull xong..." -ForegroundColor Yellow
    docker compose wait ollama-init
    Write-Ok "Server sẵn sàng. Model đã pull."
    Write-Host ""
    Write-Host "  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" -ForegroundColor Green
    Write-Host "  Setup hoàn tất! Các bước tiếp theo:" -ForegroundColor Green
    Write-Host "    1. Copy file Map*.json game vào ./data/" -ForegroundColor White
    Write-Host "    2. Chỉnh config/settings.yaml nếu cần" -ForegroundColor White
    Write-Host "    3. .\scripts\start.ps1 translate" -ForegroundColor Cyan
    Write-Host "  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" -ForegroundColor Green
}

function Invoke-Translate($extraArgs) {
    Write-Step "Bắt đầu dịch..."
    docker compose run --rm translator-app @extraArgs
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

switch ($Command) {
    "setup"      { Invoke-Setup }
    "translate"  { Invoke-Translate @() }
    "scan"       {
        Write-Step "Chạy pre-scan và tạo glossary..."
        docker compose run --rm translator-app --scan-only
        Write-Ok "Glossary lưu tại config/glossary.json — Chỉnh tay rồi chạy 'skip-scan'."
    }
    "skip-scan"  {
        if ($Files) {
            $fileArgs = ($Files -split ",") | ForEach-Object { $_.Trim() }
            Invoke-Translate @("--skip-scan", "--files") + $fileArgs
        } else {
            Invoke-Translate @("--skip-scan")
        }
    }
    "async"      { Invoke-Translate @("--async-mode", "--skip-scan") }
    "new-game"   {
        Write-Step "Reset glossary và bắt đầu dịch game mới..."
        Invoke-Translate @("--reset-glossary")
        Write-Ok "Dịch game mới hoàn tất."
    }
    "reset"      {
        Write-Step "Tạo lại glossary (chưa dịch)..."
        docker compose run --rm translator-app --reset-glossary --scan-only
        Write-Ok "Glossary mới tại config/glossary.json."
    }
    "logs"       { docker logs -f rpg_inference_server }
    "logs-app"   {
        $logFile = "logs\translate.log"
        if (Test-Path $logFile) { Get-Content $logFile -Tail 50 }
        else { Write-Warn "Chưa có log file." }
    }
    "models"     { docker exec rpg_inference_server ollama list }
    "pull-model" {
        Write-Step "Pull model: $Model"
        docker exec rpg_inference_server ollama pull $Model
    }
    "stop"       {
        Write-Step "Dừng tất cả service..."
        docker compose down
        Write-Ok "Đã dừng."
    }
    "clean"      {
        Write-Step "Dọn dẹp container..."
        docker compose down --remove-orphans
        docker image prune -f
        Write-Ok "Xong."
    }
    default      { Show-Help }
}
