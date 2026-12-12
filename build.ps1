# 构建 MiYoLauncherUpdater 免安装便携版
#
# 用法：
#   powershell -File .\build.ps1               # 常规构建（onedir 便携文件夹）
#   powershell -File .\build.ps1 -OneFile      # 额外产出一个单文件 exe
#   powershell -File .\build.ps1 -SkipCollect  # 跳过依赖校验，直接打包
#
# 产物：
#   dist\MiYoLauncherUpdater\   <- 整个文件夹拷走即可用，无需安装
#
# 注意：PowerShell 会把原生命令写到 stderr 的内容包装成 ErrorRecord，
# 若配合 $ErrorActionPreference='Stop'，PyInstaller 的正常警告会直接中断构建。
# 因此本脚本统一使用 'Continue'，并显式检查每个原生命令的 $LASTEXITCODE。

param(
    [string]$Name = "MiYoLauncherUpdater",
    [switch]$OneFile,
    [switch]$SkipCollect
)

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
Set-Location $root

function Invoke-Step {
    param(
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][scriptblock]$Command
    )
    Write-Host "==> $Label" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "$Label 失败（退出码 $LASTEXITCODE）"
    }
}

$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    throw "未找到虚拟环境 $py。请先执行： python -m venv .venv 并安装 requirements.txt"
}

# ---------------------------------------------------------------- 依赖
if (-not $SkipCollect) {
    Invoke-Step -Label '安装/校验依赖' -Command {
        & $py -m pip install --disable-pip-version-check -r (Join-Path $root 'requirements.txt')
    }
}

Invoke-Step -Label '依赖自检' -Command {
    & $py -c "import PyInstaller, rapidocr, onnxruntime, win32gui, mss, psutil, requests; print('依赖自检通过')"
}

# ---------------------------------------------------------------- 清理
foreach ($dir in @('build', 'dist')) {
    $path = Join-Path $root $dir
    if (Test-Path $path) {
        Remove-Item $path -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# ---------------------------------------------------------------- 打包参数
$common = @(
    '--noconfirm'
    '--clean'
    '--console'                     # 控制台子系统：CLI 有输出；GUI 模式运行时自行隐藏控制台
    '--noupx'                       # UPX 压缩可能损坏 onnxruntime 的 DLL
    '--name', $Name
    '--collect-all', 'rapidocr'     # 必须：OCR 模型与字典随包一起带上
    # onnxruntime 不需要 --collect-all：pyinstaller-hooks-contrib 自带的
    # hook-onnxruntime.py 会正确收集 capi 下的 DLL；用 collect-all 反而会把
    # onnxruntime.tools / .transformers 这些离线工具链一并拖进来，
    # 既增大体积又产生大量 "Hidden import not found" 噪音。
    '--hidden-import', 'win32gui'
    '--hidden-import', 'win32ui'
    '--hidden-import', 'win32con'
    '--hidden-import', 'win32api'
    '--hidden-import', 'win32process'
    # 明确排除用不到的重型模块，避免被误收集
    '--exclude-module', 'matplotlib'
    '--exclude-module', 'pandas'
    '--exclude-module', 'scipy'
    '--exclude-module', 'PyQt5'
    '--exclude-module', 'PyQt6'
    '--exclude-module', 'PySide2'
    '--exclude-module', 'PySide6'
    '--exclude-module', 'IPython'
    '--exclude-module', 'jupyter'
    '--exclude-module', 'notebook'
    '--exclude-module', 'pytest'
    '--exclude-module', 'torch'
    '--exclude-module', 'tensorflow'
)

Invoke-Step -Label '打包（onedir）' -Command {
    & $py -m PyInstaller @common --onedir (Join-Path $root 'main.py')
}

$outDir = Join-Path $root "dist\$Name"

# ---------------------------------------------------------------- 随包文件
Write-Host '==> 写入随包文件' -ForegroundColor Cyan
Copy-Item (Join-Path $root 'README.md') $outDir -Force
Copy-Item (Join-Path $root 'config.example.json') $outDir -Force

$guiCmd = @'
@echo off
rem 双击本文件打开图形界面（等价于直接双击 MiYoLauncherUpdater.exe）
start "" "%~dp0MiYoLauncherUpdater.exe"
'@
Set-Content -Path (Join-Path $outDir '启动图形界面.cmd') -Value $guiCmd -Encoding OEM

$helpCmd = @'
@echo off
chcp 65001 >nul
"%~dp0MiYoLauncherUpdater.exe" --help
echo.
pause
'@
Set-Content -Path (Join-Path $outDir '命令行帮助.cmd') -Value $helpCmd -Encoding OEM

$diagCmd = @'
@echo off
chcp 65001 >nul
echo 正在对米哈游启动器做识别测试（只截图识别，不会点击任何按钮）...
echo.
"%~dp0MiYoLauncherUpdater.exe" --action diagnose
echo.
pause
'@
Set-Content -Path (Join-Path $outDir '识别测试.cmd') -Value $diagCmd -Encoding OEM

# ---------------------------------------------------------------- 单文件
if ($OneFile) {
    Invoke-Step -Label '打包（onefile）' -Command {
        & $py -m PyInstaller @common --onefile (Join-Path $root 'main.py')
    }
}

# ---------------------------------------------------------------- 结果
$exe = Join-Path $outDir "$Name.exe"
if (-not (Test-Path $exe)) {
    throw "未找到产物 $exe"
}

$size = (Get-ChildItem $outDir -Recurse -File | Measure-Object -Property Length -Sum).Sum
Write-Host ''
Write-Host '==> 构建完成' -ForegroundColor Green
Write-Host ("输出目录 : {0}" -f $outDir)
Write-Host ("主程序   : {0}" -f $exe)
Write-Host ("总体积   : {0:N1} MB" -f ($size / 1MB))
