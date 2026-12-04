#requires -version 5.1
<#
  Kindle 熄屏封面管理（通用版 2026-11-28）：
    1=看图 2=加图 3=删图 4=替换 5=列出 6=体检  命令：kss ls/add/rm/set/preview/conn
  通用化：
    - 设备自动探测 SIZE/MODEL/ROUTE/FW/BLANKET/AGENT_VER（kss conn 体检）
    - -Size WxH / -Model <机型> / -Route A|B 显式覆盖（探测失败不再静默回退）
    - 多机型尺寸表 kss-devices.ps1（含 pw5/pw6/oasis/scribe 修正值）
    - -WhatIf dry-run：只打印计划不连设备
    - 删除/替换前备份原图到 ~/.kss/backup/<设备>/<时间>/，可 kss rollback
    - 批量加图显示逐张进度
    - 配置持久化 ~/.kss/config.json（不再用可被投毒的 %TEMP%\kss-host.txt）
  2026-12-02 多设备：
    - config.json 升级为 { current, devices }，设备身份键 = 设备端 USID，读不到退化为 ip:host:port
    - 扫描到多台时不猜，列出「备注名/机型/屏幕/尾号/IP」让用户选编号
    - 备份与回滚都按设备隔离：A 设备的备份绝不会被当成 B 设备的回滚源
    - 旧扁平配置与旧备份目录首次运行自动迁移，单设备用户零感知
    - kss rename <名字> 给当前设备自命名（kss rename 不带参数 = 清除名字）
      注意：中文名建议在浏览器工作台里改（点顶部设备名 → Rename）。从 Git Bash 调
      powershell.exe 时 argv 会按系统 ANSI 解码，中文会变乱码；在 PowerShell 窗口里直接
      输入中文则正常。
#>
param(
    [Parameter(Position=0)][string]$PosAction = "",
    [Parameter(Position=1)][string]$PosArg = "",
    [Parameter(Position=2)][string]$PosArg2 = "",
    [ValidateSet("list","add","remove","preview","replace","detect","rollback","rename","")][string]$Action = "",
    [string]$HostIP = "",
    [int]$Port = 2222,
    [string]$User = "root",
    [string]$KeyPath = "$env:USERPROFILE\.ssh\id_ed25519_kindle",
    [string]$Python = "python",
    [string]$Pick = "",
    [string]$Image = "",
    [string]$Size = "",        # 显式尺寸 WxH，覆盖设备探测
    [string]$Model = "",       # 显式机型代号（查 kss-devices.ps1）
    [ValidateSet("A","B","")] [string]$Route = "",
    [string]$Subnet = "",
    [string]$Name = "",        # kss rename <名字>：给当前设备起名（空 = 清除）
    [switch]$Yes,
    [switch]$NoPreview,
    [switch]$Color,            # 彩屏机型：保留彩色（不转灰度）
    [switch]$ColorBoost,       # 彩屏增艳：提饱和+4096 色抖动（补偿墨水屏发灰）
    [switch]$Contain,          # 完整包含：整图放入屏幕、四周补白（KOReader 式）
    [switch]$WhatIf            # dry-run：不连设备，只打印计划
)
$src = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $src "kss-common.ps1")
. (Join-Path $src "kss-devices.ps1")

# 位置参数简写
if ($PosAction) {
    $aliasMap = @{ 'ls'='list'; 'rm'='remove'; 'del'='remove'; 'set'='replace';
                  'prev'='preview'; 'view'='preview'; 'conn'='detect'; 'check'='detect';
                  'add'='add'; 'replace'='replace'; 'remove'='remove';
                  'rename'='rename'; 'name'='rename';
                  'preview'='preview'; 'list'='list'; 'detect'='detect'; 'rollback'='rollback' }
    if ($aliasMap.ContainsKey($PosAction.ToLower())) { $Action = $aliasMap[$PosAction.ToLower()] }
    else { $PosArg = $PosAction; $Action = "add" }
}
if ($PosArg) {
    if ($Action -eq "remove") { $Pick = $PosArg }
    elseif ($Action -eq "rename") { $Name = $PosArg }
    elseif ($Action -eq "replace" -and $PosArg -match '^\d+$') { $Pick = $PosArg }
    else { $Image = $PosArg }
}
if ($PosArg2) {
    if ($PosArg2 -match '^\d+$') {
        $Pick = $PosArg2
        if ($Action -eq "replace" -and $PosArg -notmatch '^\d+$' -and -not $Image) { $Image = $PosArg }
    } else {
        if ($PosArg -match '^\d+$') { $Pick = $PosArg }
        $Image = $PosArg2
    }
}

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms
$dev  = Join-Path $src "kss-device.ps1"
$conv = Join-Path $src "to-kindle-screensaver.py"
$sheet = Join-Path $src "kss-contact-sheet.py"

# 旧版单设备配置在首次运行时迁移成 devices 结构（幂等；已是新结构直接返回）
Migrate-KssConfigIfNeeded | Out-Null

# 用户是否显式指定了 -HostIP（必须在合并配置前记录：
# 合并后 $HostIP 可能来自 config.json 的当前设备，就分不清「用户点名」和「配置默认」了）
$explicitHost = [bool]$HostIP

# 配置优先级：显式参数 > config.json 当前设备 > 默认
# 顶层扁平字段仍被读取，兼容 install.ps1 等旧调用方写入的配置
$cfg = Read-KssConfig

# 目标设备：-HostIP 显式点名时按 IP 找那台，否则用 current。
# 关键：-HostIP 指向另一台时，绝不能继承 current 的 Size/Model/Route/Label，
# 否则会用 A 的屏幕尺寸去转换推给 B（B 会熄屏空白），备份也会记错设备。
$targetDev = $null
if ($explicitHost) {
    if ($cfg.PSObject.Properties['devices'] -and $null -ne $cfg.devices) {
        foreach ($p in $cfg.devices.PSObject.Properties) {
            $d = $p.Value
            if ($d.PSObject.Properties['HostIP'] -and [string]$d.HostIP -eq $HostIP) {
                $m = @{}
                $d.PSObject.Properties | ForEach-Object { $m[$_.Name] = $_.Value }
                $m['Id'] = $p.Name
                $targetDev = [pscustomobject]$m
                break
            }
        }
    }
} else {
    $targetDev = Get-KssCurrentDevice
}

if ($null -ne $targetDev) {
    if (-not $HostIP -and $targetDev.PSObject.Properties['HostIP'] -and (Test-KssHost $targetDev.HostIP)) { $HostIP = [string]$targetDev.HostIP }
    # 用 PSBoundParameters 判断是否显式传参：Port/User/KeyPath 有默认值，
    # 不能靠比较默认值判断（用户显式传 -Port 2222 时也会被误判成未指定）
    if (-not $PSBoundParameters.ContainsKey('Port') -and $targetDev.PSObject.Properties['Port'] -and $targetDev.Port) { $Port = [int]$targetDev.Port }
    if (-not $Route -and $targetDev.PSObject.Properties['Route'] -and $targetDev.Route) { $Route = [string]$targetDev.Route }
    if (-not $Size -and $targetDev.PSObject.Properties['Size'] -and $targetDev.Size) { $Size = [string]$targetDev.Size }
    if (-not $Model -and $targetDev.PSObject.Properties['Model'] -and $targetDev.Model) { $Model = [string]$targetDev.Model }
    if (-not $PSBoundParameters.ContainsKey('User') -and $targetDev.PSObject.Properties['User'] -and $targetDev.User) { $User = [string]$targetDev.User }
    if (-not $PSBoundParameters.ContainsKey('KeyPath') -and $targetDev.PSObject.Properties['KeyPath'] -and $targetDev.KeyPath) { $KeyPath = [string]$targetDev.KeyPath }
} else {
    # 旧扁平格式兜底（迁移失败或用户手改了 config）
    if (-not $HostIP -and $cfg.PSObject.Properties['HostIP'] -and (Test-KssHost $cfg.HostIP)) { $HostIP = $cfg.HostIP }
    if (-not $PSBoundParameters.ContainsKey('Port') -and $cfg.PSObject.Properties['Port'] -and $cfg.Port) { $Port = [int]$cfg.Port }
    if (-not $Route -and $cfg.PSObject.Properties['Route']) { $Route = $cfg.Route }
    if (-not $Size -and $cfg.PSObject.Properties['Size']) { $Size = $cfg.Size }
    if (-not $Model -and $cfg.PSObject.Properties['Model']) { $Model = $cfg.Model }
}

# 当前设备身份键：备份目录/回滚都靠它隔离。扫描或 detect 后确定。
$script:DeviceKey = $null
if ($null -ne $targetDev -and $targetDev.PSObject.Properties['Id'] -and $targetDev.Id) {
    $script:DeviceKey = [string]$targetDev.Id
} elseif ($HostIP) {
    # 目标设备不在配置里（-HostIP 指向没登记过的地址）：先用 ip: 兜底键，
    # 等 detect 拿到真 USID 后由 Get-DetectInfo 换成 USID 键并合并备份目录
    $script:DeviceKey = Get-KssDeviceKey -DetectInfo $null -HostIP $HostIP -Port $Port
}

# 按 IP 找已登记设备：身份键可能还没升级成 USID（配置里是 ip: 键或其他旧键），
# 这时按身份键查不到，但按 IP 仍能定位到同一条记录，用来显示备注名/机型。
function Get-KssDeviceByHostIP {
    param([string]$HostIP)
    if (-not $HostIP) { return $null }
    $c = Read-KssConfig
    if (-not ($c.PSObject.Properties['devices'] -and $null -ne $c.devices)) { return $null }
    foreach ($p in $c.devices.PSObject.Properties) {
        $d = $p.Value
        if ($d.PSObject.Properties['HostIP'] -and [string]$d.HostIP -eq $HostIP) {
            $m = @{}
            $d.PSObject.Properties | ForEach-Object { $m[$_.Name] = $_.Value }
            $m['Id'] = $p.Name
            return [pscustomobject]$m
        }
    }
    return $null
}

# 展示名：优先备注名，其次机型+屏幕，再退到序列号/IP
function Get-DeviceDisplayName {
    param($Dev)
    if ($null -eq $Dev) { return "" }
    $label = ""
    if ($Dev.PSObject.Properties['Label'] -and $Dev.Label) { $label = [string]$Dev.Label }
    if ($label) { return $label }
    $model = ""
    if ($Dev.PSObject.Properties['Model'] -and $Dev.Model) { $model = [string]$Dev.Model }
    if ($model) { return $model }
    if ($Dev.PSObject.Properties['Id']) { return [string]$Dev.Id }
    return "未知设备"
}

# 序列号尾 4 位：列表里区分同型号多台，又不把完整序列号打在屏幕上
function Get-DeviceKeyTail {
    param([string]$Key)
    if (-not $Key) { return "????" }
    if ($Key.Length -le 4) { return $Key }
    return $Key.Substring($Key.Length - 4)
}

# 扫描并选择设备：
#   1) 已显式 -HostIP：直接连，不扫
#   2) 扫描网段，收集全部候选（旧实现遇到第一台就 return，多设备会永远只认第一台）
#   3) 只有一台：直接连；多台：列出「备注名/机型/屏幕/尾号/IP」让用户输入编号，绝不猜
function Ensure-Connection {
    # 显式 -HostIP 或配置里已有当前设备：直接连，不扫
    if ($explicitHost -or $HostIP) { return $true }
    $subnets = @()
    if ($Subnet) { $subnets += $Subnet.TrimEnd('.') }
    else {
        $localIps = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' } | ForEach-Object { $_.IPAddress })
        $subnets = @($localIps | Where-Object { $_.LastIndexOf('.') -gt 0 } |
            ForEach-Object { $_.Substring(0, $_.LastIndexOf('.')) } | Select-Object -Unique)
    }
    if ($subnets.Count -eq 0) { $subnets = @("192.168.1") }
    $arpOut = @((Invoke-Native -CmdArgs @("arp", "-a")).Out)
    $candidates = @()
    foreach ($sn in $subnets) {
        $escaped = [regex]::Escape($sn)
        $candidates += ($arpOut | Where-Object { $_ -match "^\s*$escaped\." } |
            ForEach-Object { ($_ -split '\s+')[1] } | Where-Object { $_ })
        $candidates += "$sn.222"
    }
    $candidates = @($candidates | Select-Object -Unique | Where-Object { (Test-KssHost $_) -and $_ -notmatch '^(127\.|169\.254\.)' })
    # 配置里记住的 IP 也要进候选：设备可能刚换过 IP 但 arp 表还没刷新，
    # 或者设备不在 arp 缓存里；不补进来就会「配置里有这台、扫描却找不到」。
    $cfgScan = Read-KssConfig
    $remembered = @()
    if ($cfgScan.PSObject.Properties['devices'] -and $null -ne $cfgScan.devices) {
        foreach ($p in $cfgScan.devices.PSObject.Properties) {
            $d = $p.Value
            if ($d.PSObject.Properties['HostIP'] -and $d.HostIP -and (Test-KssHost ([string]$d.HostIP))) { $remembered += [string]$d.HostIP }
        }
    }
    $candidates = @($candidates + $remembered | Select-Object -Unique)
    Write-Host "`n正在查找 Kindle..." -ForegroundColor Cyan

    $found = @()
    $seenKeys = @{}
    # 已知 IP 优先探测（顺序靠前，命中后仍继续扫，以便多设备都能登记）
    $ordered = @()
    foreach ($ip in $remembered) { if ($ordered -notcontains $ip) { $ordered += $ip } }
    foreach ($ip in $candidates) { if ($ordered -notcontains $ip) { $ordered += $ip } }

    foreach ($ip in $ordered) {
        $r = @((Invoke-Native -CmdArgs @("ssh", "-p", "$Port", "-i", $KeyPath,
            "-o", "ConnectTimeout=3", "-o", "StrictHostKeyChecking=no", "-o", "LogLevel=Error",
            "${User}@${ip}", "sh /mnt/us/kss-agent.sh detect")).Out)
        if (($r -join ' ') -match 'SIZE=') {
            $info = @{}
            foreach ($line in $r) { if ($line -match '^([A-Z_]+)=(.*)$') { $info[$Matches[1]] = $Matches[2] } }
            $key = Get-KssDeviceKey -DetectInfo $info -HostIP $ip -Port $Port
            # 同一台设备可能在 arp 表里出现两次；按身份键去重
            if ($seenKeys.ContainsKey($key)) { continue }
            $seenKeys[$key] = $true
            $found += [pscustomobject]@{ Key = $key; HostIP = $ip; Info = $info }
        }
    }

    if ($found.Count -eq 0) {
        Write-Host "`n没有找到 Kindle。按下面顺序试一遍：" -ForegroundColor Red
        Write-Host "  1. 按一下 Kindle 的电源键，等屏幕亮起来，再等半分钟。"
        Write-Host "  2. 看 Kindle 连的 Wi-Fi，和这台电脑是不是同一个（名字一样）。"
        Write-Host "  3. 如果之前有人帮你弄过 Kindle，问问他 SSH 有没有打开。"
        Write-Host "  4. 都确认过了还不行，就把这个窗口拍下来找人帮忙。"
        Write-Host "  （懂电脑的人可以直接加 -HostIP 192.168.x.x 指定地址。）"
        return $false
    }

    $picked = $found[0]
    if ($found.Count -gt 1) {
        # 多台：不猜。让用户按编号选，避免把图推到隔壁那台
        Write-Host "`n找到 $($found.Count) 台设备，请选一台：" -ForegroundColor Cyan
        for ($i = 0; $i -lt $found.Count; $i++) {
            $f = $found[$i]
            $devCfg = Get-KssDeviceById $f.Key
            # 身份键未升级时（配置里还是旧键）按 IP 兜底找备注名
            if ($null -eq $devCfg) { $devCfg = Get-KssDeviceByHostIP $f.HostIP }
            $name = Get-DeviceDisplayName $devCfg
            if (-not $name) { $name = "（未命名）" }
            $model = '?'
            if ($f.Info.ContainsKey('MODEL') -and $f.Info['MODEL'] -and $f.Info['MODEL'] -ne 'unknown') { $model = $f.Info['MODEL'] }
            $screen = '?'
            if ($f.Info.ContainsKey('SIZE') -and $f.Info['SIZE'] -and $f.Info['SIZE'] -ne 'unknown') { $screen = $f.Info['SIZE'] }
            $tail = Get-DeviceKeyTail $f.Key
            Write-Host ("  {0}) {1}  机型 {2}  屏幕 {3}  尾号 {4}  IP {5}" -f ($i + 1), $name, $model, $screen, $tail, $f.HostIP)
        }
        $sel = Read-Host "输入编号（直接回车用 1，q 退出）"
        if ($sel -eq 'q') { return $false }
        if (-not $sel) { $sel = "1" }
        if ($sel -notmatch '^\d+$' -or [int]$sel -lt 1 -or [int]$sel -gt $found.Count) {
            Write-Host "无效编号：$sel" -ForegroundColor Red
            return $false
        }
        $picked = $found[[int]$sel - 1]
    }

    $script:HostIP = $picked.HostIP
    # 用 detect 结果补全机型/屏幕/身份键，并登记到 devices（保留已有备注名）
    if ($picked.Info.ContainsKey('MODEL') -and $picked.Info['MODEL'] -ne 'unknown' -and -not $Model) { $script:Model = $picked.Info['MODEL'] }
    if ($picked.Info.ContainsKey('SIZE') -and $picked.Info['SIZE'] -ne 'unknown' -and -not $Size) { $script:Size = $picked.Info['SIZE'] }
    $params = @{ HostIP = $picked.HostIP; Port = $Port; User = $User; KeyPath = $KeyPath }
    if ($Route) { $params['Route'] = $Route }
    $script:DeviceKey = Register-KssDevice -DetectInfo $picked.Info -Params $params
    # detect 结果已拿到，直接复用，避免 Get-DetectInfo 再 ssh 一次
    $script:DetectInfo = $picked.Info
    Write-Host "已选设备：$($picked.HostIP)（身份 $($script:DeviceKey)）" -ForegroundColor Green
    return $true
}

# 一次 detect 结果复用（原来调两次 ssh）
$script:DetectInfo = $null
function Get-DetectInfo {
    if ($null -ne $script:DetectInfo) { return $script:DetectInfo }
    $out = @((Invoke-Native -CmdArgs @($dev, "-Op", "detect", "-HostIP", $HostIP,
        "-Port", "$Port", "-User", $User, "-KeyPath", $KeyPath)).Out)
    $info = @{}
    foreach ($line in $out) { if ($line -match '^([A-Z_]+)=(.*)$') { $info[$Matches[1]] = $Matches[2] } }
    $script:DetectInfo = $info
    # 手动指定 -HostIP 时也补登记一次：用真实 USID 纠正可能只是 ip: 兜底的设备键，
    # 并把机型/屏幕写进 devices，下次多设备选择时能显示「机型 + 屏幕」。
    if ($info.ContainsKey('SIZE')) {
        $params = @{ HostIP = $HostIP; Port = $Port; User = $User; KeyPath = $KeyPath }
        if ($Route) { $params['Route'] = $Route }
        try { $script:DeviceKey = Register-KssDevice -DetectInfo $info -Params $params } catch { }
    }
    return $info
}
function Resolve-Size {
    $info = Get-DetectInfo
    # 优先级：-Size > -Model 查表 > 设备 SIZE > 探测失败硬失败
    if ($Size) { return $Size }
    if ($Model) {
        $s = Get-KssSizeForModel $Model
        if ($s) { return $s }
        Write-Host "警告：机型 $Model 不在尺寸表，回退设备探测。" -ForegroundColor Yellow
    }
    if ($info.ContainsKey('SIZE') -and $info['SIZE'] -match '^\d+x\d+$') { return $info['SIZE'] }
    # 探测失败：绝不静默回退 Basic4 尺寸（别的机型会熄屏空白）
    throw "无法从设备读取屏幕尺寸，且未指定 -Size/-Model。请用 -Size 1072x1448 或 -Model kt4 显式指定（机型对照见 kss-devices.ps1）。"
}
function Get-Images {
    @((Invoke-Native -CmdArgs @($dev, "-Op", "list", "-HostIP", $HostIP, "-Port", "$Port",
        "-User", $User, "-KeyPath", $KeyPath)).Out) |
        Where-Object { [string]$_ -match '^bg_ss\d+\.png$' } | ForEach-Object { ([string]$_).Trim() }
}
function Backup-Target {
    param([string]$Name)
    # 删除/替换前把原图拉回本地备份（不可逆操作的兜底）
    # 备份落在当前设备自己的根下：~/.kss/backup/<设备身份键>/<时间戳>/
    # 这样回滚时只会在本设备目录里找，不会把 A 设备的旧图当成 B 设备的屏保恢复回去。
    $info = Get-DetectInfo
    $dir = if ($info.ContainsKey('DIR')) { $info['DIR'] } else { "/var/local/custom_screensavers" }
    $key = $script:DeviceKey
    if (-not $key) { $key = Get-KssDeviceKey -DetectInfo $info -HostIP $HostIP -Port $Port; $script:DeviceKey = $key }
    $root = Get-KssBackupRoot $key
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $bk = Join-Path $root $stamp
    if (-not (Test-Path $bk)) { New-Item -ItemType Directory -Force -Path $bk | Out-Null }
    $local = Join-Path $bk $Name
    $r = Invoke-Native -CmdArgs @("scp", "-P", "$Port", "-i", $KeyPath,
        "-o", "StrictHostKeyChecking=no", "${User}@${HostIP}:$dir/$Name", $local)
    if ($r.Code -eq 0 -and (Test-Path $local)) { Write-Host "  已备份原图 → $local" -ForegroundColor DarkGray }
    else { Write-Host "  备份失败（原图可能不存在），继续操作" -ForegroundColor Yellow }
}
function Convert-And-Push {
    param([string]$Src, [int]$Index, [string]$Sz)
    $name = "bg_ss{0:D2}.png" -f $Index
    if ($WhatIf) { Write-Host ("  [dry-run] 转换 {0} → {1} ({2})，scp → install → sha 校验" -f (Split-Path $Src -Leaf), $name, $Sz) -ForegroundColor DarkYellow; return }
    $tmp = New-KssTempFile -Prefix "kss-$name-"
    # -Color：彩屏机型（ColorSoft 等）保留 RGB，不转 8-bit 灰度
    # -Contain：整图完整放入屏幕，四周补白（KOReader 式），不裁内容
    $convArgs = @($Python, $conv, $Src, $tmp, $Sz)
    if ($Color) { $convArgs += "--color" }
    if ($ColorBoost) { $convArgs += "--color-boost" }
    if ($Contain) { $convArgs += "--contain" }
    $convR = Invoke-Native -CmdArgs $convArgs
    if ($convR.Code -ne 0 -or -not (Test-Path $tmp)) { throw "转换失败: $Src — $($convR.Out -join ' ')" }
    $pushArgs = @($dev, "-Op", "push", "-HostIP", $HostIP, "-Port", "$Port",
        "-User", $User, "-KeyPath", $KeyPath, "-Index", "$Index", "-LocalFile", $tmp)
    # 未显式指定路线时不传空字符串，交给设备端 detect；PS 5.1 的 string[] 参数不接受空元素
    if ($Route) { $pushArgs += @("-Route", $Route) }
    $pushR = Invoke-Native -CmdArgs $pushArgs
    if ($pushR.Code -ne 0) { throw "推送失败: $name — $($pushR.Out -join ' ')" }
    Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    Write-Host "  OK $name" -ForegroundColor Green
}

Write-Host "`n=== Kindle 熄屏封面管理 ===" -ForegroundColor Green
Write-Host "开始前先做两件事（做了再往下）：" -ForegroundColor Yellow
Write-Host "  1. 按一下 Kindle 的电源键，让屏幕亮起来，等半分钟。"
Write-Host "  2. 确认 Kindle 和这台电脑连的是同一个 Wi-Fi。"
if (-not $Action) {
    Write-Host "`n你想做什么？输入前面的数字，然后按回车：" -ForegroundColor Cyan
    Write-Host "  1  看看现在有哪些屏保，每张是几号"
    Write-Host "  2  加新图片（会让你用鼠标选文件，不用打字输路径）"
    Write-Host "  3  删掉某几张"
    Write-Host "  4  用新图片换掉某一张"
    Write-Host "  5  只列出屏保文件名"
    Write-Host "  6  检查 Kindle 连得正不正常"
    $c = Read-Host "输入 1/2/3/4/5/6"
    $Action = switch ($c) {
        "1"{"preview"} "2"{"add"} "3"{"remove"} "4"{"replace"}
        "5"{"list"} "6"{"detect"} default { Write-Host "没看懂，请输入 1 到 6 之间的一个数字。"; exit }
    }
}

# dry-run / 回滚 / 改名都不需要连设备
if (-not $WhatIf -and $Action -notin @("rollback", "rename") -and -not (Ensure-Connection)) { exit }

if ($Action -eq "rename") {
    # 自命名：只改当前设备在 devices 里的 Label，不动连接参数、不动备份目录。
    # 空名字 = 清除备注（界面/体检退回显示机型+尾号）。
    # 之所以不需要连设备：名字是本地元数据，设备离线也该能改。
    $cfgR = Read-KssConfig
    $mapR = ConvertTo-KssMap $cfgR
    $devMapR = @{}
    if ($mapR.ContainsKey('devices') -and $null -ne $mapR['devices']) { $devMapR = ConvertTo-KssMap $mapR['devices'] }
    $curR = if ($mapR.ContainsKey('current')) { [string]$mapR['current'] } else { "" }
    if (-not $curR -or -not $devMapR.ContainsKey($curR)) {
        Write-Host "还没有登记任何设备。先连一次设备（kss conn），再来命名。" -ForegroundColor Yellow
        exit
    }
    $devR = ConvertTo-KssMap $devMapR[$curR]
    $newName = "$Name".Trim()
    if ($newName) {
        if ($newName.Length -gt 40) { $newName = $newName.Substring(0, 40) }
        $devR['Label'] = $newName
        $devMapR[$curR] = $devR
        Save-KssConfig @{ devices = $devMapR; current = $curR }
        Write-Host ("已命名：{0}（身份尾号 {1}）" -f $newName, (Get-DeviceKeyTail $curR)) -ForegroundColor Green
    } else {
        if ($devR.ContainsKey('Label')) { $devR.Remove('Label') | Out-Null }
        $devMapR[$curR] = $devR
        Save-KssConfig @{ devices = $devMapR; current = $curR }
        Write-Host ("已清除备注名（身份尾号 {0}）" -f (Get-DeviceKeyTail $curR)) -ForegroundColor Green
    }
    exit
}

if ($Action -eq "rollback") {
    # 回滚只认当前设备的备份根：~/.kss/backup/<设备身份键>/
    # 为什么不跨设备：不同机型的屏保尺寸/目录不同，拿 A 的图恢复 B 会直接花屏或空白；
    # 且用户期望「撤销我刚才的操作」，跨设备恢复是另一件事，必须显式切换当前设备再做。
    if (-not (Ensure-Connection)) { exit }
    # 先拿一次 detect：它会把真实 USID 登记进来，并在需要时把 ip: 旧键的备份目录
    # 迁移到 USID 键下（见 Register-KssDevice）。因此必须在确定备份根之前调用，
    # 否则会去一个刚被搬空的 ip: 目录里找备份，误报「没有备份」。
    $infoRb = Get-DetectInfo
    if (-not $script:DeviceKey) {
        $script:DeviceKey = Get-KssDeviceKey -DetectInfo $infoRb -HostIP $HostIP -Port $Port
    }
    $bkRoot = Get-KssBackupRoot $script:DeviceKey
    $dirs = @(Get-ChildItem $bkRoot -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
    if ($dirs.Count -eq 0) {
        Write-Host "这台设备还没有备份（身份 $($script:DeviceKey)）。" -ForegroundColor Yellow
        Write-Host "  备份目录：$bkRoot" -ForegroundColor DarkGray
        Write-Host "  回滚只恢复本设备的备份；要恢复别的设备，请先切换到那台设备。" -ForegroundColor DarkGray
        exit
    }
    $latest = $dirs[0].FullName
    $files = @(Get-ChildItem $latest -File | Where-Object { $_.Name -match '^bg_ss\d+\.png$' })
    if ($files.Count -eq 0) { Write-Host "最近备份里没有屏保图：$latest" -ForegroundColor Yellow; exit }
    Write-Host "设备 $($script:DeviceKey) 的最近备份：$latest（$($files.Count) 张）" -ForegroundColor Cyan
    $files | ForEach-Object { Write-Host "  $($_.Name)" }
    $ok = if ($Yes) { 'y' } else { Read-Host "把这些图恢复到设备？(y/N)" }
    if ($ok -notmatch '^[yY]$') { Write-Host "已取消"; exit }
    foreach ($f in $files) { Convert-And-Push $f.FullName ([int]($f.BaseName -replace 'bg_ss','')) (Resolve-Size) }
    exit
}

$info = if (-not $WhatIf) { Get-DetectInfo } else { @{} }
if ($Action -eq "detect") {
    Write-Host "`n--- 设备体检 ---" -ForegroundColor Cyan
    foreach ($k in @('SIZE','MODEL','USID','ROUTE','DIR','COUNT','BLANKET','FW','AGENT_VER')) {
        if ($info.ContainsKey($k)) { Write-Host ("  {0,-10} {1}" -f $k, $info[$k]) }
    }
    $agentVer = if ($info.ContainsKey('AGENT_VER')) { [int]$info['AGENT_VER'] } else { 0 }
    # agent 期望版本：3 = 增加 USID（多设备身份）。低于它就提示重推，
    # 用 -lt 而非 -ne，避免以后升到 4 又误报「版本旧」。
    if ($agentVer -lt 3) { Write-Host "  设备端 agent 版本旧（当前 $agentVer，期望 ≥3），请重新运行 install.ps1 推送。" -ForegroundColor Yellow }
    if ($info.ContainsKey('BLANKET') -and $info['BLANKET'] -match 'ad_screensaver') {
        Write-Host "  广告版（ad_screensaver）：系统屏保可能覆盖自定义图，本工具不内置去广告。" -ForegroundColor Yellow
    }
    if ($info.ContainsKey('FW') -and $info['FW'] -match '5\.16\.3|5\.1[789]|5\.2') {
        Write-Host "  新固件（≥5.16.3）：旧 MobileRead hack 可能失效，路线 B 请先确认可用。" -ForegroundColor Yellow
    }
    exit
}

$size = if ($WhatIf -and $Size) { $Size } elseif ($WhatIf -and $Model) { (Get-KssSizeForModel $Model) } elseif ($WhatIf) { "?" } else { Resolve-Size }
$count = if ($info.ContainsKey('COUNT')) { $info['COUNT'] } else { '?' }
Write-Host ("设备 {0}  屏幕 {1}  路线 {2}  已有 {3} 张" -f $HostIP, $size, $(if($Route){$Route}else{$(if($info.ContainsKey('ROUTE')){$info['ROUTE']}else{'?'})}), $count) -ForegroundColor Green
# 多设备时把身份键打出来，方便确认「现在操作的是哪台」（尾号即可，不必露完整序列号）
if ($script:DeviceKey) {
    $devLabel = ""
    $devCfgNow = Get-KssDeviceById $script:DeviceKey
    if ($null -eq $devCfgNow) { $devCfgNow = Get-KssDeviceByHostIP $HostIP }
    if ($devCfgNow) { $devLabel = Get-DeviceDisplayName $devCfgNow }
    Write-Host ("  当前设备身份：{0}（尾号 {1}）{2}" -f $script:DeviceKey, (Get-DeviceKeyTail $script:DeviceKey), $(if($devLabel){" · $devLabel"}else{""})) -ForegroundColor DarkGray
}
$names = if ($WhatIf) { @() } else { @(Get-Images) }

if ($Action -eq "list") {
    if ($names.Count -eq 0) { Write-Host "（设备里没有屏保图）" -ForegroundColor Yellow }
    else { $names | ForEach-Object { Write-Host "  $_" } }
    exit
}
if ($Action -eq "preview") {
    if ($WhatIf) { Write-Host "  [dry-run] 拉图拼联系表并打开"; exit }
    Write-Host "正在拉图生成预览..." -ForegroundColor Cyan
    $r = Invoke-Native -CmdArgs @($Python, $sheet, "--host", $HostIP, "--port", "$Port", "--user", $User, "--key", $KeyPath)
    if ($r.Code -ne 0) { throw "预览失败 — $($r.Out -join ' ')" }
    Write-Host "预览图已打开。" -ForegroundColor Green
    exit
}
if ($Action -eq "remove") {
    Write-Host "`n当前图:" -ForegroundColor Cyan; $names | ForEach-Object { Write-Host "  $_" }
    if ($names.Count -eq 0 -and -not $WhatIf) { Write-Host "没有可删的图"; exit }
    $pick = $Pick; if (-not $pick) { $pick = Read-Host "编号（逗号分隔，q 退出）" }
    if ($pick -eq 'q') { exit }
    $parts = @($pick -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' })
    $bad = @($parts | Where-Object { $_ -notmatch '^\d+$' })
    if ($bad.Count -gt 0) { Write-Host "无效编号：$($bad -join ',')" -ForegroundColor Red; exit }
    $idxs = @($parts | ForEach-Object { [int]$_ } | Where-Object { $_ -ge 0 -and $_ -le 99 } | Sort-Object -Unique)
    if ($idxs.Count -eq 0) { Write-Host "没有有效编号"; exit }
    $targets = @($idxs | Where-Object { ($names -contains ("bg_ss{0:D2}.png" -f $_)) -or $WhatIf })
    Write-Host "将删除:"; $targets | ForEach-Object { Write-Host ("  bg_ss{0:D2}.png" -f $_) }
    $ok = if ($Yes -or $WhatIf) { 'y' } else { Read-Host "确认删除？(y/N)" }
    if ($ok -notmatch '^[yY]$') { Write-Host "已取消"; exit }
    foreach ($i in $targets) {
        $n = "bg_ss{0:D2}.png" -f $i
        if ($WhatIf) { Write-Host "  [dry-run] remove $n"; continue }
        Backup-Target $n
        $rmArgs = @($dev, "-Op", "remove", "-HostIP", $HostIP, "-Port", "$Port",
            "-User", $User, "-KeyPath", $KeyPath, "-Index", "$i")
        if ($Route) { $rmArgs += @("-Route", $Route) }
        $r = Invoke-Native -CmdArgs $rmArgs
        if ($r.Code -ne 0) { Write-Host ("删除失败: {0} — {1}" -f $n, ($r.Out -join ' ')) -ForegroundColor Red }
    }
    exit
}
if ($Action -eq "add" -or $Action -eq "replace") {
    $isReplace = ($Action -eq "replace")
    if ($isReplace) { Write-Host "`n当前图:" -ForegroundColor Cyan; $names | ForEach-Object { Write-Host "  $_" } }
    if ($Image) { $files = @($Image) }
    else {
        $dlg = New-Object System.Windows.Forms.OpenFileDialog
        $dlg.Title = if ($isReplace) { "选择要替换的图" } else { "选择要添加的图（可多选）" }
        $dlg.Multiselect = -not $isReplace
        $dlg.Filter = "图片|*.png;*.jpg;*.jpeg;*.bmp;*.webp|所有文件|*.*"
        if ($dlg.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { Write-Host "已取消"; exit }
        $files = @($dlg.FileNames)
    }
    if ($isReplace) {
        $idxRaw = $Pick; if (-not $idxRaw) { $idxRaw = Read-Host "替换哪个编号？（0-99）" }
        if ($idxRaw -notmatch '^\d+$' -or [int]$idxRaw -lt 0 -or [int]$idxRaw -gt 99) { Write-Host "无效编号：$idxRaw" -ForegroundColor Red; exit }
        $idx = [int]$idxRaw
        $n = "bg_ss{0:D2}.png" -f $idx
        $preview = New-KssTempFile -Prefix "kss-preview-"
        if ($WhatIf) { Write-Host "  [dry-run] 替换 $n ← $(Split-Path $files[0] -Leaf) ($size)"; exit }
        $r = Invoke-Native -CmdArgs @($Python, $conv, $files[0], $preview, $size)
        if ($r.Code -ne 0) { throw "转换失败 — $($r.Out -join ' ')" }
        if (-not $NoPreview) { Write-Host "已打开样例，看完确认。" -ForegroundColor Yellow; Start-Process $preview }
        $ok = if ($Yes) { 'y' } else { Read-Host "替换 $n 吗？(y/N)" }
        if ($ok -notmatch '^[yY]$') { Write-Host "已取消"; exit }
        Backup-Target $n
        Convert-And-Push $files[0] $idx $size
        Remove-Item $preview -Force -ErrorAction SilentlyContinue
        Write-Host "完成：$n 已替换" -ForegroundColor Green
    } else {
        $used = @($names | ForEach-Object { if ($_ -match 'bg_ss(\d+)\.png') { [int]$Matches[1] } })
        $free = @(); for ($i = 0; $free.Count -lt $files.Count -and $i -lt 100; $i++) { if ($used -notcontains $i) { $free += $i } }
        if ($free.Count -lt $files.Count) { throw "空闲编号不足（最多 100 张）" }
        Write-Host "`n将添加（编号 ← 文件）:" -ForegroundColor Cyan
        for ($j = 0; $j -lt $files.Count; $j++) { Write-Host ("  bg_ss{0:D2}.png  <- {1}" -f $free[$j], (Split-Path $files[$j] -Leaf)) }
        $ok = if ($Yes -or $WhatIf) { 'y' } else { Read-Host "确认添加？(y/N)" }
        if ($ok -notmatch '^[yY]$') { Write-Host "已取消"; exit }
        $env:PYTHONUTF8 = "1"
        for ($j = 0; $j -lt $files.Count; $j++) {
            Write-Host ("  [{0}/{1}] bg_ss{2:D2} ← {3}" -f ($j+1), $files.Count, $free[$j], (Split-Path $files[$j] -Leaf)) -ForegroundColor Cyan
            Convert-And-Push $files[$j] $free[$j] $size
        }
        if ($WhatIf) { Write-Host "完成（dry-run，未改动设备）。" -ForegroundColor DarkYellow }
        else {
            Write-Host "完成。当前图:" -ForegroundColor Green
            Get-Images | ForEach-Object { Write-Host "  $_" }
        }
    }
    exit
}
