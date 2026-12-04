# SlotRecorder 內網安裝檔站：在「固定開機的那台電腦」上，用系統管理員身分執行一次：
#   在這個檔案上按右鍵 →「以 PowerShell 執行」；或在系統管理員 PowerShell 輸入：
#   powershell -ExecutionPolicy Bypass -File .\安裝成內網服務.ps1  [-Port 8790] [-Remote 192.168.0.0/16]
# 執行後會做三件事：(1) 找到 Python  (2) 開防火牆 port  (3) 建立開機自動啟動的排程工作，並立刻啟動
# 跟素材網站（8780）同一種架法，兩個可以放在同一台。
param([int]$Port = 8790, [string]$Remote = 'LocalSubnet')
$ErrorActionPreference = 'Stop'
$site = Split-Path -Parent $MyInvocation.MyCommand.Path

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host '請用「系統管理員身分」執行這個檔案。' -ForegroundColor Red; exit 1 }

# 1) Python (3.8 以上)
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py -or $py -like '*WindowsApps*') { $py = (Get-Command py -ErrorAction SilentlyContinue).Source }
if (-not $py) { Write-Host '找不到 Python。請先安裝 Python 3（https://www.python.org/ ，安裝時勾選 Add to PATH），再執行一次。' -ForegroundColor Red; exit 1 }
Write-Host "Python: $py"

# 2) 防火牆：只開這個 port，預設只限同網段
$rule = "SlotRecorderApkHub $Port"
Get-NetFirewallRule -DisplayName $rule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $rule -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -RemoteAddress $Remote | Out-Null
Write-Host "防火牆已開放 TCP $Port（來源：$Remote）"

# 3) 開機自動啟動（不需要有人登入），掛掉會自動重啟
$task = 'SlotRecorderApkHub'
Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
$act  = New-ScheduledTaskAction -Execute $py -Argument "`"$site\serve_apk.py`" $Port" -WorkingDirectory $site
$trg  = New-ScheduledTaskTrigger -AtStartup
$set  = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$prin = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName $task -Action $act -Trigger $trg -Settings $set -Principal $prin | Out-Null
Start-ScheduledTask -TaskName $task
Start-Sleep -Seconds 3

$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | Select-Object -First 1).IPAddress
try { $code = (Invoke-WebRequest "http://127.0.0.1:$Port/manifest.json" -UseBasicParsing -TimeoutSec 10).StatusCode } catch { $code = $_.Exception.Message }
Write-Host "本機測試：$code"
Write-Host "完成。安裝檔站：http://${ip}:$Port/" -ForegroundColor Green
Write-Host "上傳密碼在 $site\upload_token.txt（只填到主更新台 SlotRecorder 的 config.json 的 apk_hub_token，其他電腦不用）"
Write-Host "（要停用：Unregister-ScheduledTask -TaskName $task；移除防火牆：Remove-NetFirewallRule -DisplayName '$rule'）"
