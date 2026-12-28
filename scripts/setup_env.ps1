# HotVault 环境安装脚本（Windows / PowerShell）
# 用法：
#   .\scripts\setup_env.ps1                 # 按 requirements.txt 装
#   .\scripts\setup_env.ps1 -UseLock        # 按 requirements.lock 严格复现
#   .\scripts\setup_env.ps1 -SkipBrowser    # 不装 Chromium
#
# 只做四件事：检查 Python、建 .venv、装依赖、装 Chromium；装完提示下一步。

param(
    [switch]$UseLock,
    [switch]$SkipBrowser,
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Write-Host "项目根目录：$root" -ForegroundColor Cyan

function Find-Python {
    if ($PythonExe) { return $PythonExe }
    foreach ($name in @("python", "py")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    return ""
}

$py = Find-Python
if (-not $py) {
    Write-Host "没找到 Python。请先安装 Python 3.11/3.12（安装时勾选 Add to PATH）后重跑。" -ForegroundColor Red
    exit 1
}

$verOutput = & $py -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
Write-Host "检测到 Python $verOutput ($py)"
$minor = [int]($verOutput -split '\.')[1]
$major = [int]($verOutput -split '\.')[0]
if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 11)) {
    Write-Host "需要 Python 3.11 或更高版本，当前是 $verOutput。" -ForegroundColor Red
    exit 1
}

$venv = Join-Path $root ".venv"
$vpy = Join-Path $venv "Scripts\python.exe"

if (-not (Test-Path $vpy)) {
    Write-Host "创建虚拟环境 .venv ..." -ForegroundColor Cyan
    & $py -m venv $venv
} else {
    Write-Host "复用已有虚拟环境 .venv" -ForegroundColor Cyan
}

Write-Host "升级 pip ..." -ForegroundColor Cyan
& $vpy -m pip install -U pip --disable-pip-version-check

$reqFile = if ($UseLock) { "requirements.lock" } else { "requirements.txt" }
$reqPath = Join-Path $root $reqFile
if (-not (Test-Path $reqPath)) {
    Write-Host "找不到 $reqFile，退出。" -ForegroundColor Red
    exit 1
}
Write-Host "安装依赖（$reqFile），首次会比较久 ..." -ForegroundColor Cyan
& $vpy -m pip install -r $reqPath --disable-pip-version-check
if ($LASTEXITCODE -ne 0) {
    Write-Host "依赖安装失败。若卡在 archivebox / scrapling，请按 README 从源码安装这两项后重跑。" -ForegroundColor Yellow
}

if (-not $SkipBrowser) {
    Write-Host "安装 Chromium（Playwright）..." -ForegroundColor Cyan
    $pw = Join-Path $venv "Scripts\playwright.exe"
    if (Test-Path $pw) { & $pw install chromium }
    else { Write-Host "没找到 playwright，跳过浏览器内核安装。" -ForegroundColor Yellow }
}

Write-Host ""
Write-Host "检查系统依赖：" -ForegroundColor Cyan
$ffmpeg = Join-Path $root "engines\pyvideotrans\ffmpeg\ffmpeg.exe"
if (Test-Path $ffmpeg) {
    Write-Host "  ffmpeg  : 找到了 engines\pyvideotrans\ffmpeg\ffmpeg.exe"
} elseif (Get-Command ffmpeg -ErrorAction SilentlyContinue) {
    Write-Host "  ffmpeg  : 使用 PATH 中的版本"
} else {
    Write-Host "  ffmpeg  : 缺失。剪辑与音轨检测会失败，请装 ffmpeg 并加入 PATH。" -ForegroundColor Yellow
}

$argos = Join-Path $root "engines\argos\packages"
if (Test-Path $argos) { Write-Host "  argos   : 离线语言包已就位" }
else { Write-Host "  argos   : 未找到 engines\argos\packages，翻译不可用。解压 Release 的 hotvault-engines-argos.zip 到项目根目录。" -ForegroundColor Yellow }

$pvt = Join-Path $root "engines\pyvideotrans"
if (Test-Path $pvt) {
    $pvtpy = Join-Path $pvt ".venv\Scripts\python.exe"
    if (Test-Path $pvtpy) { Write-Host "  video   : pyVideoTrans 环境已就位" }
    else { Write-Host "  video   : 已有引擎源码但缺 .venv，按 docs\环境说明.md 第五节补建" -ForegroundColor Yellow }
} else {
    Write-Host "  video   : 未装 pyVideoTrans（视频翻译不可用，其余功能不受影响）"
}

Write-Host ""
Write-Host "完成。启动方式：" -ForegroundColor Green
Write-Host "  双击 start.bat，或"
Write-Host "  .\.venv\Scripts\python.exe app.py"
Write-Host "控制台地址 http://127.0.0.1:18765（端口被占用时设 HOTVAULT_PORT）"
