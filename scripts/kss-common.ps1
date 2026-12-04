#requires -version 5.1
<#
  Kindle 屏保工具共享函数（由 install.ps1 复制到 ~/.kss，各脚本 dot-source）。
  2026-11-28 新增：
    - 统一 Invoke-Native（修 CmdArgs.Count=1 时 1..0 的经典 PS 陷阱）
    - 配置持久化 config.json（取代 %TEMP%\kss-host.txt 这个全局可写的投毒面）
    - IP/主机名校验（防止缓存被改成 1.2.3.4 把私钥送去攻击者）
    - GUID 临时文件（并发 kss 进程不再互相覆盖）
  2026-12-02 多设备支持：
    - config.json 从「单组扁平字段」升级为 { current, devices: { <设备身份键>: {...} } }
    - 设备身份键优先用设备端 detect 的 USID（/proc/usid 完整序列号），读不到退化为 ip:<host>:<port>
    - 备份按设备隔离：~/.kss/backup/<设备>/<时间戳>/，回滚只在当前设备目录里找，绝不跨设备
    - 旧扁平配置首次运行自动迁移；旧备份目录挪到 backup\_legacy\<时间戳>\
    - 顶层仍镜像当前设备字段，旧脚本（install.ps1 / kss-device.ps1）不改也能继续工作
#>
$ErrorActionPreference = "Stop"

# 统一 native 调用：EAP=Continue 期间收集输出，靠 $LASTEXITCODE 判断成败。
# PS 5.1 在 EAP=Stop 下会把原生命令的 stderr 包装成 RemoteException 终止脚本。
function Invoke-Native {
    param([Parameter(Mandatory=$true)][AllowEmptyCollection()][string[]]$CmdArgs)
    if ($null -eq $CmdArgs -or $CmdArgs.Count -eq 0) {
        return [pscustomobject]@{ Code = 1; Out = @("native 命令为空（通常是 dry-run 未连设备时误调用，属调用方逻辑错误）") }
    }
    $oldEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        # PS 5.1：@($array[1..]) 会把整个数组当成单个参数（数组→string 转换失败）。
        # 用 Invoke-Expression 拼接命令行，参数逐一 quote，绕开该限制。
        $parts = @()
        foreach ($a in $CmdArgs) {
            # 双引号包裹，内部 $ 和反引号都要转义：配置里的 $ 不会被当作变量展开。
            $v = ([string]$a).Replace('`','``').Replace('$','`$').Replace('"','`"')
            if ($v -match '\s') { $v = '"' + $v + '"' }
            $parts += $v
        }
        $expr = ($parts -join ' ')
        $out = Invoke-Expression $expr 2>&1 | ForEach-Object { [string]$_ }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $oldEap
    }
    return [pscustomobject]@{ Code = $code; Out = @($out) }
}

function Get-KssConfigPath {
    $dir = Join-Path $env:USERPROFILE ".kss"
    return Join-Path $dir "config.json"
}

# 读取配置（不存在则返回空对象）。
# 新结构：current（当前设备身份键）+ devices（设备字典）；旧结构：顶层 HostIP/Port/... 扁平字段。
function Read-KssConfig {
    $path = Get-KssConfigPath
    if (-not (Test-Path $path)) { return [pscustomobject]@{} }
    try {
        return (Get-Content $path -Raw -Encoding UTF8 | ConvertFrom-Json)
    } catch {
        return [pscustomobject]@{}
    }
}

# 把 hashtable / IDictionary / PSCustomObject 统一成 hashtable，方便按键读写。
# detect 结果（hashtable）与 config.json 反序列化结果（PSCustomObject）类型不一致，
# 设备相关函数都先过这一层，避免 .ContainsKey 与 .PSObject 混用报错。
function ConvertTo-KssMap {
    param($Value)
    $map = @{}
    if ($null -eq $Value) { return $map }
    if ($Value -is [hashtable]) {
        foreach ($k in $Value.Keys) { $map[[string]$k] = $Value[$k] }
        return $map
    }
    if ($Value -is [System.Collections.IDictionary]) {
        foreach ($k in $Value.Keys) { $map[[string]$k] = $Value[$k] }
        return $map
    }
    foreach ($p in $Value.PSObject.Properties) {
        # 只取数据属性（NoteProperty/Property），跳过方法
        if ($p.MemberType -eq 'NoteProperty' -or $p.MemberType -eq 'Property') { $map[$p.Name] = $p.Value }
    }
    return $map
}

# 设备身份键：优先 USID（设备端 /proc/usid 完整序列号），读不到退化为 ip:<HostIP>:<Port>。
# 用序列号做键，DHCP 换 IP 后仍认得出是同一台；IP 键只是兜底（旧配置迁移时也用它）。
# 兼容 detect 结果的两种类型：hashtable（kss-device.ps1 解析出来）与 PSCustomObject。
function Get-KssDeviceKey {
    param($DetectInfo, [string]$HostIP, [int]$Port = 2222)
    if ($null -ne $DetectInfo) {
        $usid = $null
        if ($DetectInfo -is [hashtable]) {
            if ($DetectInfo.ContainsKey('USID')) { $usid = $DetectInfo['USID'] }
        } elseif ($DetectInfo -is [System.Collections.IDictionary]) {
            if ($DetectInfo.Contains('USID')) { $usid = $DetectInfo['USID'] }
        } else {
            $prop = $DetectInfo.PSObject.Properties['USID']
            if ($null -ne $prop) { $usid = $prop.Value }
        }
        if ($null -ne $usid -and "$usid" -ne "") { return [string]$usid }
    }
    # 反引号转义冒号，避免 "$HostIP:" 被当成作用域限定符
    return "ip:$HostIP`:$Port"
}

# 设备键可能含冒号（ip:192.168.1.5:2222），Windows 文件名不允许，落盘前统一转义。
# 只影响目录名，config.json 里的身份键保持原样。
function ConvertTo-KssSafeName {
    param([string]$Value)
    if (-not $Value) { return "_unknown" }
    $s = $Value -replace '[\\/:*?"<>|\s]', '_'
    $s = $s.Trim([char[]]"_.")
    if (-not $s) { return "_unknown" }
    return $s
}

# 每台设备一个备份根：~/.kss/backup/<设备身份键>/，不存在则创建。
# 备份按设备隔离，rollback 只在自己目录里找，避免把 A 设备的图恢复成 B 设备的屏保。
function Get-KssBackupRoot {
    param([string]$DeviceKey)
    $safe = ConvertTo-KssSafeName $DeviceKey
    $root = Join-Path (Join-Path $env:USERPROFILE ".kss\backup") $safe
    if (-not (Test-Path $root)) { New-Item -ItemType Directory -Force -Path $root | Out-Null }
    return $root
}

# 保存配置：$Values 中的非空字段合并进顶层，同时保持 devices 子对象完整不被覆盖丢失。
# 兼容约定：旧调用方（install.ps1 只传 HostIP/Port/...）写的是「当前设备」，
# 因此设备级字段同时写进 devices[current]，再把该设备字段镜像回顶层，
# 旧脚本继续读顶层字段即可，不会出现顶层与 devices 分叉。
function Save-KssConfig {
    param([hashtable]$Values)
    $path = Get-KssConfigPath
    $dir = Split-Path $path
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $existing = Read-KssConfig
    $obj = @{}
    $existing.PSObject.Properties | ForEach-Object { $obj[$_.Name] = $_.Value }
    if ($Values) {
        foreach ($k in $Values.Keys) {
            if ($null -ne $Values[$k] -and "$($Values[$k])" -ne "") { $obj[$k] = $Values[$k] }
        }
    }
    $deviceFields = @('HostIP','Port','User','KeyPath','Route','Size','Model','Label','Screen','Subnet')
    $devMap = @{}
    if ($obj.ContainsKey('devices') -and $null -ne $obj['devices']) { $devMap = ConvertTo-KssMap $obj['devices'] }
    if ($devMap.Keys.Count -gt 0 -and $obj.ContainsKey('current') -and "$($obj['current'])" -ne "") {
        $cur = [string]$obj['current']
        if ($devMap.ContainsKey($cur)) {
            $dev = ConvertTo-KssMap $devMap[$cur]
            # 旧调用方传来的扁平字段写进当前设备条目，保持单一事实来源
            if ($Values) {
                foreach ($k in $deviceFields) {
                    if ($Values.ContainsKey($k) -and $null -ne $Values[$k] -and "$($Values[$k])" -ne "") { $dev[$k] = $Values[$k] }
                }
            }
            $devMap[$cur] = $dev
            $obj['devices'] = $devMap
            # 镜像回顶层，供 install.ps1 / kss-device.ps1 等只读顶层的旧代码使用
            foreach ($k in $deviceFields) {
                if ($dev.ContainsKey($k) -and $null -ne $dev[$k] -and "$($dev[$k])" -ne "") { $obj[$k] = $dev[$k] }
            }
        }
    }
    # -Depth 必须够深：PS 5.1 默认 2，会把 devices.<id> 序列化成 "@{...}" 字符串
    $obj | ConvertTo-Json -Depth 8 -Compress | Set-Content $path -Encoding UTF8
}

# 当前设备：新结构取 devices[current]；只有一台时也接受它；旧扁平结构返回顶层字段。
# 返回 $null 表示「配置里没有可用设备」（例如多台但没有 current）。
function Get-KssCurrentDevice {
    $cfg = Read-KssConfig
    $map = ConvertTo-KssMap $cfg
    $devMap = @{}
    if ($map.ContainsKey('devices') -and $null -ne $map['devices']) { $devMap = ConvertTo-KssMap $map['devices'] }
    if ($devMap.Keys.Count -gt 0) {
        $id = ""
        if ($map.ContainsKey('current') -and $null -ne $map['current']) { $id = [string]$map['current'] }
        if (-not $id -or -not $devMap.ContainsKey($id)) {
            # current 缺失或指向已删除设备：只有一台时直接用它，多台时交给调用方选择
            if ($devMap.Keys.Count -eq 1) {
                foreach ($k in $devMap.Keys) { $id = [string]$k }
            } else {
                return $null
            }
        }
        $dev = ConvertTo-KssMap $devMap[$id]
        $dev['Id'] = $id
        return [pscustomobject]$dev
    }
    # 旧扁平格式：顶层就是唯一设备
    if ($map.ContainsKey('HostIP') -and "$($map['HostIP'])" -ne "") {
        $legacy = @{}
        foreach ($k in @('HostIP','Port','User','KeyPath','Route','Size','Model','Label','Screen','Subnet','LastSeen')) {
            if ($map.ContainsKey($k) -and $null -ne $map[$k]) { $legacy[$k] = $map[$k] }
        }
        $p = 2222
        if ($legacy.ContainsKey('Port') -and $legacy['Port']) { $p = [int]$legacy['Port'] }
        $legacy['Id'] = "ip:$($legacy['HostIP'])`:$p"
        return [pscustomobject]$legacy
    }
    return $null
}

# 按身份键读设备条目（不要求它是 current），供列表/备注名显示用。
function Get-KssDeviceById {
    param([string]$Id)
    if (-not $Id) { return $null }
    $cfg = Read-KssConfig
    $map = ConvertTo-KssMap $cfg
    if (-not $map.ContainsKey('devices') -or $null -eq $map['devices']) { return $null }
    $devMap = ConvertTo-KssMap $map['devices']
    if (-not $devMap.ContainsKey($Id)) { return $null }
    $dev = ConvertTo-KssMap $devMap[$Id]
    $dev['Id'] = $Id
    return [pscustomobject]$dev
}

# 切换当前设备指针。只改 current，不动 devices。
function Set-KssCurrentDevice {
    param([string]$Id)
    if (-not $Id) { return }
    $cfg = Read-KssConfig
    $map = ConvertTo-KssMap $cfg
    $devMap = @{}
    if ($map.ContainsKey('devices') -and $null -ne $map['devices']) { $devMap = ConvertTo-KssMap $map['devices'] }
    if (-not $devMap.ContainsKey($Id)) {
        throw "配置里没有这台设备：$Id（先用 kss conn 扫描登记）"
    }
    Save-KssConfig @{ current = $Id }
}

# 登记/更新一台设备：按身份键写进 devices，刷新 LastSeen，保留已有 Label（重扫不丢备注名）。
# DetectInfo 允许 hashtable 或 PSCustomObject（内部用 ConvertTo-KssMap 统一处理）。
function Register-KssDevice {
    param($DetectInfo, [hashtable]$Params)
    if ($null -eq $Params) { $Params = @{} }
    $hostIp = ""
    if ($Params.ContainsKey('HostIP')) { $hostIp = [string]$Params['HostIP'] }
    $port = 2222
    if ($Params.ContainsKey('Port') -and $Params['Port']) { $port = [int]$Params['Port'] }
    $key = Get-KssDeviceKey -DetectInfo $DetectInfo -HostIP $hostIp -Port $port

    $cfg = Read-KssConfig
    $map = ConvertTo-KssMap $cfg
    $devMap = @{}
    if ($map.ContainsKey('devices') -and $null -ne $map['devices']) { $devMap = ConvertTo-KssMap $map['devices'] }

    # 反向保护：这次 detect 没读到 USID（agent 旧 / /proc/usid 不可读）→ key 退化成 ip:，
    # 但配置里同一 IP+端口已有 USID 条目。此时沿用已有 USID 键，不新建 ip: 条目，
    # 否则同一台设备会分裂成两个条目、两套备份目录。
    if ($key -match '^ip:' -and $hostIp) {
        foreach ($k in @($devMap.Keys)) {
            if ([string]$k -match '^ip:') { continue }
            $old = ConvertTo-KssMap $devMap[$k]
            $oldHost = if ($old.ContainsKey('HostIP')) { [string]$old['HostIP'] } else { "" }
            $oldPort = 2222
            if ($old.ContainsKey('Port') -and $old['Port']) { $oldPort = [int]$old['Port'] }
            if ($oldHost -and $oldHost -eq $hostIp -and $oldPort -eq $port) { $key = [string]$k; break }
        }
    }

    $dev = @{}
    if ($devMap.ContainsKey($key)) { $dev = ConvertTo-KssMap $devMap[$key] }

    # 身份键升级合并：旧配置迁移出来的是 ip:<host>:<port> 键（当时拿不到 USID），
    # 这次 detect 拿到真 USID 后要把它并进来，否则同一台设备会有两个条目、
    # 两套备份目录（backup/<ip:...>/ 与 backup/<USID>/），回滚就翻不到旧备份。
    # 两个保护：
    #   1) 只在「新键是真 USID」时合并——若这次 detect 没读到 USID（agent 旧或 /proc/usid
    #      不可读），新键会退化成 ip:，此时合并会把已有的 USID 键降级并搬走备份目录；
    #   2) 判定同一台用「HostIP + Port 相同」而不是「键以 ip: 开头」——旧键形式可能不止一种。
    if ($key -notmatch '^ip:') {
        $legacyKeys = @()
        foreach ($k in @($devMap.Keys)) {
            if ([string]$k -eq $key) { continue }
            $old = ConvertTo-KssMap $devMap[$k]
            $oldHost = if ($old.ContainsKey('HostIP')) { [string]$old['HostIP'] } else { "" }
            $oldPort = 2222
            if ($old.ContainsKey('Port') -and $old['Port']) { $oldPort = [int]$old['Port'] }
            if ($oldHost -and $oldHost -eq $hostIp -and $oldPort -eq $port) { $legacyKeys += [string]$k }
        }
        foreach ($lk in $legacyKeys) {
            $old = ConvertTo-KssMap $devMap[$lk]
            # 只补齐新条目没有的字段，已有值（含用户备注名）优先
            foreach ($k in $old.Keys) {
                if (-not $dev.ContainsKey($k) -and $null -ne $old[$k] -and "$($old[$k])" -ne "") { $dev[$k] = $old[$k] }
            }
            $devMap.Remove($lk)
            # 旧备份目录跟着改名，历史备份不丢
            $oldRoot = Join-Path (Join-Path $env:USERPROFILE ".kss\backup") (ConvertTo-KssSafeName $lk)
            $newRoot = Join-Path (Join-Path $env:USERPROFILE ".kss\backup") (ConvertTo-KssSafeName $key)
            if ((Test-Path $oldRoot) -and -not (Test-Path $newRoot)) {
                try { Move-Item -LiteralPath $oldRoot -Destination $newRoot -ErrorAction Stop } catch { }
            }
        }
    }

    foreach ($k in @('HostIP','Port','User','KeyPath','Route','Label')) {
        if ($Params.ContainsKey($k) -and $null -ne $Params[$k] -and "$($Params[$k])" -ne "") { $dev[$k] = $Params[$k] }
    }
    if (-not $dev.ContainsKey('HostIP') -and $hostIp) { $dev['HostIP'] = $hostIp }
    if (-not $dev.ContainsKey('Port')) { $dev['Port'] = $port }

    # 用 detect 结果补全机型/屏幕，便于多设备时展示「机型 + 屏幕」
    # detect 探测失败时会输出 unknown，不能当成真实机型写进配置
    $di = ConvertTo-KssMap $DetectInfo
    if ($di.ContainsKey('MODEL') -and "$($di['MODEL'])" -ne "" -and "$($di['MODEL'])" -ne 'unknown') { $dev['Model'] = [string]$di['MODEL'] }
    if ($di.ContainsKey('SIZE') -and "$($di['SIZE'])" -ne "" -and "$($di['SIZE'])" -ne 'unknown') { $dev['Screen'] = [string]$di['SIZE'] }
    if ($di.ContainsKey('USID') -and "$($di['USID'])" -ne "") { $dev['USID'] = [string]$di['USID'] }

    $dev['LastSeen'] = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ss")
    $devMap[$key] = $dev
    # 只传 devices/current：若把旧顶层字段一起传进来，Save 会把它写进新设备条目（串号）
    Save-KssConfig @{ devices = $devMap; current = $key }
    return $key
}

# 旧配置迁移：顶层 HostIP 且没有 devices → 包成 devices{ip:<host>:<port>} + current。
# 迁移时设备可能不在线、拿不到 USID，所以先用 ip 键；下次 kss conn 会补登 USID 条目。
# 旧备份目录（backup\<yyyyMMdd-HHmmss>\）挪到 backup\_legacy\<时间戳>\，
# 避免被当成某台设备的备份根（回滚会翻到别的设备的图）。
function Migrate-KssConfigIfNeeded {
    $path = Get-KssConfigPath
    if (-not (Test-Path $path)) { return $false }
    $cfg = Read-KssConfig
    $map = ConvertTo-KssMap $cfg
    $devMap = @{}
    if ($map.ContainsKey('devices') -and $null -ne $map['devices']) { $devMap = ConvertTo-KssMap $map['devices'] }
    if ($devMap.Keys.Count -gt 0) { return $false }   # 已是新结构

    if (-not ($map.ContainsKey('HostIP') -and "$($map['HostIP'])" -ne "")) { return $false }

    $port = 2222
    if ($map.ContainsKey('Port') -and $map['Port']) { $port = [int]$map['Port'] }
    $hostIp = [string]$map['HostIP']
    $key = "ip:$hostIp`:$port"

    $dev = @{}
    foreach ($k in @('HostIP','Port','User','KeyPath','Route','Size','Model','Label','Screen','Subnet')) {
        if ($map.ContainsKey($k) -and $null -ne $map[$k] -and "$($map[$k])" -ne "") { $dev[$k] = $map[$k] }
    }
    if (-not $dev.ContainsKey('Port')) { $dev['Port'] = $port }
    $dev['LastSeen'] = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ss")

    $devices = @{}
    $devices[$key] = $dev
    Save-KssConfig @{ devices = $devices; current = $key }

    # 旧备份：backup\<时间戳>\ → backup\_legacy\<时间戳>\
    $bkRoot = Join-Path $env:USERPROFILE ".kss\backup"
    if (Test-Path $bkRoot) {
        $legacyRoot = Join-Path $bkRoot "_legacy"
        $oldDirs = @(Get-ChildItem $bkRoot -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match '^\d{8}-\d{6}$' })
        foreach ($d in $oldDirs) {
            if (-not (Test-Path $legacyRoot)) { New-Item -ItemType Directory -Force -Path $legacyRoot | Out-Null }
            $dest = Join-Path $legacyRoot $d.Name
            if (Test-Path $dest) { $dest = Join-Path $legacyRoot ("{0}-{1}" -f $d.Name, (Get-Date -Format 'HHmmssfff')) }
            try { Move-Item -LiteralPath $d.FullName -Destination $dest -ErrorAction Stop }
            catch { Write-Warning "旧备份目录迁移失败：$($d.FullName) — $($_.Exception.Message)" }
        }
    }
    return $true
}

# 校验 IP 或简单主机名；拒绝空白、路径分隔符、$ 等危险字符
function Test-KssHost {
    param([string]$Value)
    if (-not $Value) { return $false }
    if ($Value -match '^(\d{1,3}\.){3}\d{1,3}$') {
        $oct = $Value -split '\.'
        foreach ($o in $oct) { if ([int]$o -gt 255) { return $false } }
        return $true
    }
    # 主机名：字母数字、点、连字符
    return ($Value -match '^[A-Za-z0-9][A-Za-z0-9.\-]*$')
}

# 唯一临时文件（GUID，避免并发 kss 进程互相覆盖）
function New-KssTempFile {
    param([string]$Prefix = "kss-", [string]$Suffix = ".png")
    return Join-Path $env:TEMP ("{0}{1}{2}" -f $Prefix, [guid]::NewGuid().ToString('N'), $Suffix)
}
