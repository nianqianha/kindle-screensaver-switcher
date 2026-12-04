# 进阶说明

`README.md` 只讲三分钟上手。这个文件放细节：命令行全表、工作台各页面、机型尺寸、路线、备份、名词和教程。

[← 回到 README](../README.md)

## 一、使用前提

本工具仅适用于你本人拥有、且已完成越狱的 Kindle。工具本身不含越狱组件、不提供去广告、不分发厂商固件。

需要满足：

1. 设备已越狱，并开着 SSH（端口 2222）。
2. 电脑上有可用的 SSH 私钥，默认路径 `%USERPROFILE%\.ssh\id_ed25519_kindle`；放在别处时安装用 `-KeyPath` 指定，之后记在 `%USERPROFILE%\.kss\config.json`。
3. 设备和电脑在同一个局域网。
4. 操作时设备是醒着的。设备休眠时 SSH 不通，按电源键唤醒等约 30 秒。

越狱与 SSH 的配置见文末「相关教程」，这部分要你自己做，工具不代劳。

## 二、安装细节

双击 `install.bat`，或：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

安装程序会：

- 检查 Python 与 Pillow（缺 Pillow 自动装）；
- 把运行脚本复制到 `%USERPROFILE%\.kss`；
- 在 PowerShell 5.1 与 7 的配置里注册 `kss` 命令；
- 设备在线时把 `kss-agent.sh` 推到设备 `/mnt/us/`，并回读 SHA-256 校验；离线则跳过，可稍后补推。

装完要重开 PowerShell 窗口，`kss` 才生效。

## 三、命令行

```powershell
kss                          打开交互菜单
kss add C:\pic.jpg           添加一张图片
kss add C:\pic.jpg 3         指定编号
kss ls                       列出设备上的屏保
kss preview                  生成带编号的预览图
kss rm 5                     删除第 5 张（kss rm "2,5" 删多张）
kss set C:\pic.jpg 3         用图片替换第 3 张
kss conn                     查看设备状态
kss rollback                 恢复最近一次备份
kss rename 书房那台          给当前设备起名（不带参数=清除）
```

常用开关：

| 开关 | 作用 |
|---|---|
| `-Color` | 彩屏机型保留彩色（默认 8-bit 灰度） |
| `-ColorBoost` | 彩屏增艳：饱和度 ×1.35、对比 ×1.06、4096 色抖动 |
| `-Contain` | 完整包含：整图缩放、四周补白（不裁内容） |
| `-Model pw5` / `-Size 1264x1680` | 显式指定尺寸，覆盖自动探测 |
| `-Route A` / `-Route B` | 显式指定屏保路线 |
| `-WhatIf` | 只打印计划，不连设备 |

不带参数运行 `kss` 会进交互菜单，功能与上面一致，适合不想记命令的情况。

### 批处理入口

`scripts\bats\` 下另有几个双击脚本：

| 脚本 | 用途 |
|---|---|
| `open-menu.bat` | 交互菜单 |
| `add-image.bat` | 把图片拖到图标上即添加（支持多张） |
| `check-device.bat` | 检查连接状态 |
| `restore-backup.bat` | 恢复最近一次备份 |
| `crop-image.bat` | 打开独立选图页（不依赖本地服务） |
| `set-web-password.bat` | 设置公网访问密码 |

## 四、浏览器工作台

双击 `start-workbench.bat` 会启动一个只监听本机的服务，并自动打开工作台。使用期间别关那个黑窗口，关了网页就停。

服务本身默认不弹浏览器，只有这个 bat 传 `--open`；直接 `python kss-server.py` 不会开窗。

### 4.1 设备壁纸

![工作台](screenshots/readme/workbench.png)

- 每张显示缩略图、编号、尺寸、文件大小、修改时间；选中后可看大图、模拟熄屏、删除。
- 编号按日常习惯从 **1** 开始；设备文件名仍从 `bg_ss00.png` 起（页面第 1 张 = `bg_ss00.png`）。
- 系统屏保按编号轮播，没有「当前正在用哪张」的单一状态，页面不会编一个假状态。
- 设备离线时页面约 2 秒内给出提示和「连接帮助」，不会一直转圈；看过的缩略图会缓存，离线时仍能看到上次拉取的图。
- 删除会先把原图备份到本机（`kss rollback` 可恢复）。

### 4.2 连接设置

![连接设置](screenshots/readme/connection.png)

- **设备地址 / 端口 / 用户名**：可直接编辑，点「保存并连接」立即生效，写进 `%USERPROFILE%\.kss\config.json`。
- **搜索设备**：扫本机网段里开着 2222 的主机，列候选让你点。
- **测试连接**：用当前参数试连，不保存；失败会说清是睡眠、地址不对还是私钥不对。
- **SSH 私钥**：下拉列出 `~/.ssh` 下的私钥，选中即用；也可展开「粘贴私钥内容导入」，工具校验格式、统一换行后存为 `~/.ssh/id_ed25519_kindle`。私钥只在本机读写，不会上传。
- **设备清单**：连过的设备按身份（序列号）分开记，可改名、移除、切换。读不到序列号时用 `ip:host:port` 临时键并标注。

地址、端口、用户名保存前都会校验，任一项非法则整次拒绝，避免半截配置把连接弄坏。

### 4.3 选图裁剪

![选图裁剪](screenshots/readme/crop.png)

1. 点「点击选图」或把图拖进去。
2. 选机型（设备在线时自动按屏幕尺寸选中）；选区比例随之锁定。
3. 拖框选区，四角缩放、框内移动；右侧实时预览。
4. 设编号与份数，点「推送到 Kindle」，或「导出 PNG」只导出。

三个开关：

| 开关 | 什么时候用 |
|---|---|
| 保留彩色 | 彩屏机型（ColorSoft 等）。默认输出 8-bit 灰度 |
| 彩屏增艳 | 补偿墨水屏发灰：提饱和 + 4096 色抖动。勾了更接近原图观感 |
| 完整包含 | 整张图都要、宁可四周留白。勾选后不需要拖框 |

独立页 `kss-crop.html`（`crop-image.bat` 打开）功能相同，不需要本地服务。

### 4.4 通过自己的域名访问（可选）

默认只在本机可用。要用域名访问，推荐部署到自己的服务器（见 [server-deploy.md](server-deploy.md)），或用 Cloudflare Tunnel（见 [cloudflare-tunnel.md](cloudflare-tunnel.md)）。要点：

- 首次要设访问密码（`set-web-password.bat`），密码以 PBKDF2 哈希存在本机；公网必须登录。
- 隧道方案需要 `cloudflared` 且域名托管在 Cloudflare；家里电脑主动外连，不用开路由器端口。
- 公网与本地同一套功能（查看、推送、删除），删除同样先备份。
- 登录会话是 30 天有效的 HMAC 签名 Cookie；连续输错 5 次锁 15 分钟。
- 电脑关机或休眠时域名就不可用，这是家庭宽带方案的限制。

## 五、尺寸与路线

工具会从设备读屏幕尺寸、机型和屏保路线，不用手填。系统屏保**不缩放**图片，尺寸不符就不显示。自动探测失败时会中止并提示，不会拿默认值硬上。

```powershell
kss add C:\pic.jpg -Model pw5         按机型代号
kss add C:\pic.jpg -Size 1264x1680    直接给宽高
kss add C:\pic.jpg -Route B           指定路线
```

常见尺寸（机型代号与尺寸维护在 `kss-devices.ps1`）：

| 设备 | 屏幕尺寸 |
|---|---|
| Kindle Basic 4、Paperwhite 3/4、Voyage、Oasis 1 | 1072×1448 |
| Paperwhite 5 | 1236×1648 |
| Paperwhite 6、Oasis 2/3、ColorSoft | 1264×1680 |
| Kindle Scribe | 1860×2480 |
| Paperwhite 1/2 | 758×1024 |
| Kindle 4/5、Kindle 7/8/10 / Touch | 600×800 |
| Kindle DX/DXG | 824×1200 |

两条路线：

- **路线 A**：系统原生 blanket，图写 `/var/local/custom_screensavers/`，需要 root。
- **路线 B**：MobileRead ScreenSavers Hack，图写 `/mnt/us/screensavers/`，不动系统分区，但要先装插件。

广告版（Special Offers）的系统屏保可能盖住自定义图，`kss conn` 会提示；本工具不去广告。固件 5.16.3+ 上旧版 MobileRead 插件可能失效，用路线 B 前先确认可用。装了 KOReader 的设备可能同时画自己的屏保，与系统屏保差 1–2 秒，属正常；不要把 `preventScreenSaver` 设成 1。

## 六、备份与恢复

删除或替换前，工具会把原图备份到：

```
%USERPROFILE%\.kss\backup\<设备身份>\<时间戳>\bg_ssNN.png
```

`kss rollback` 或 `restore-backup.bat` 恢复**当前设备**最近一次备份。备份按设备隔离，不会把 A 设备的图恢复到 B 上。

## 七、名词

| 术语 | 说明 |
|---|---|
| SSH | 从电脑登录设备的协议，传图的前提 |
| 越狱 | 解除 Kindle 系统限制，装 SSH 和自定义屏保都要 |
| 私钥 | SSH 认证用的密钥文件，一般在用户目录的 `.ssh` |
| 屏保编号 | 每张屏保对应一个编号（00、01…），删除/替换按编号 |
| 路线 A / B | 图片放哪的两种方案，工具一般能自动识别 |
| blanket | Kindle 里管屏保的系统模块 |
| ScreenSavers Hack | MobileRead 的屏保插件，对应路线 B |

## 八、相关教程

以下链接 2026-11-28 验证可访问，按机型与固件选。

**越狱（必做）**

- [KindleModding 越狱向导](https://kindlemodding.org/jailbreak-wizard.html)：填机型与固件版本，自动推荐方法。建议从这里开始。
- [WinterBreak 越狱教程](https://kindlemodding.org/jailbreaking/WinterBreak/)：固件 5.16.3+ 的新型号。
- [Legacy 越狱方法合集](https://kindlemodding.org/jailbreaking/Legacy/index.html)：较老型号（Kindle 2/3/4、早期 Paperwhite）。

**开启 SSH（必做）**

- [KOReader 内置 SSH 插件](https://github.com/koreader/koreader/tree/master/plugins/SSH.koplugin)：已装 KOReader 可直接在插件菜单启动。
- [KUAL SSH/SFTP 启动器](https://github.com/mzlogin/kual-ssh-sftp-server)：中文说明，KUAL 里一键开停。
- [dropbear-ssh](https://github.com/akshaylahudkar/dropbear-ssh)：独立 SSH 服务，走 KPM 安装，不依赖 KOReader。

**路线 B 所需插件（可选）**

- [MobileRead ScreenSavers Hack](https://www.mobileread.com/forums/showthread.php?t=195474)：首帖有安装步骤与适用机型。只在用路线 B 时需要。

**社区**

- [KindleModding 主页](https://kindlemodding.org/)：越狱、hotfix、KUAL/MRPI、KOReader 的索引。
- [MobileRead Kindle 论坛](https://www.mobileread.com/forums/forumdisplay.php?f=140) / [Developer's Corner](https://www.mobileread.com/forums/forumdisplay.php?f=150)。

## 九、项目结构

根目录只放日常双击入口与文档：`install.bat`、`start-workbench.bat`、`README.md`、`LICENSE`；各语言 README 在 `docs/README/`。

`scripts/` 下：

| 文件 | 作用 |
|---|---|
| `install.ps1` | 安装入口 |
| `manage-screensaver.ps1` | 命令行主入口 |
| `kss-device.ps1` | 设备操作封装 |
| `kss-common.ps1` | 公共函数（配置、设备键、备份根） |
| `kss-devices.ps1` | 机型与尺寸表 |
| `kss-agent.sh` | 设备端执行敏感操作，**必须留在设备 `/mnt/us/`** |
| `kss-probe.py` | 安装时环境探测 |
| `kss-contact-sheet.py` | 生成带编号的预览图 |
| `to-kindle-screensaver.py` | 图片转换（灰度/彩色/包含/增艳） |
| `kss-crop.html` | 独立选图页（单文件） |
| `kss-server.py` / `kss-workbench.html` | 本地工作台服务与页面 |

历史 GUI（`models.py`、`converter.py`、`device.py`、`deploy.py`、`gui_qt.py`）不作为交付入口，也不在公开仓库里。
