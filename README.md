**简体中文** | [English](docs/README/README.en.md) | [繁體中文](docs/README/README.zh-TW.md) | [日本語](docs/README/README.ja.md) | [한국어](docs/README/README.ko.md)

# Kindle 屏保替换工具

把你喜欢的图片换成 Kindle 的熄屏封面。**选图 → 框选 → 推送**，三步完成。

![浏览器工作台](docs/screenshots/readme/workbench.png)

## 三分钟上手

### 第 1 步：装一次

双击 `install.bat`。装完**重新打开** PowerShell 窗口，`kss` 命令才会生效。

需要 Windows 和 Python 3；没有 Python 时安装程序会告诉你。

### 第 2 步：连上设备

双击 `start-workbench.bat`，浏览器会自动打开工作台。

第一次用，先点顶部「连接设置」，填上 Kindle 的 IP，点「保存并连接」。
不知道 IP 就点「搜索设备」，工具会扫一遍你的网段。

> 前提：Kindle 已越狱并开着 SSH（2222 端口），且和电脑连着同一个 Wi-Fi。
> 这两件事怎么弄，见 [越狱与 SSH 教程](docs/advanced.md#八相关教程)。

![连接设置](docs/screenshots/readme/connection.png)

### 第 3 步：换图

1. 点「选图裁剪」，点「点击选图」选一张本地图片；
2. 在图上拖动青色框，选中想显示的那一块（四角可缩放）；
3. 设「编号」= 想替换第几张，点「推送到 Kindle」。

![选图裁剪](docs/screenshots/readme/crop.png)

按一下电源键让设备熄屏，看到的就是新图。推之前会自动备份设备上的原图，推错了用 `kss rollback` 撤销。

## 想做什么，看这张表

| 我想…… | 怎么做 |
|---|---|
| 看设备上现在有哪些图 | 工作台「设备壁纸」 |
| 换掉其中一张 | 裁剪页把「编号」设成那张，推送 |
| 删掉一张 | 「设备壁纸」选中它 → 「删除这张」（会先备份） |
| 撤销上一次操作 | `kss rollback` |
| 只导出图片、不推送 | 裁剪页点「导出 PNG」 |
| 整张图都要，四周留白也行 | 勾「完整包含」，不用拖框 |
| 设备是彩屏（ColorSoft） | 勾「保留彩色」，再勾「彩屏增艳」更好看 |
| 设备连不上 | 按电源键唤醒，等 30 秒，再点「重新连接」 |
| 想用命令行 | 在 PowerShell 输入 `kss` 打开菜单 |

## 常见问题

| 现象 | 原因与处理 |
|---|---|
| 连不上，提示 2222 没响应 | 设备在休眠。按电源键唤醒、等 30 秒，确认同一 Wi-Fi |
| 推送成功但熄屏没变化 | 尺寸不匹配。执行 `kss conn` 看屏幕尺寸，选对机型或勾「完整包含」 |
| 杀毒软件报警 | 工具会调用系统自带的 ssh/scp，属误报，允许运行即可 |
| 熄屏时两张图先后出现 | 系统屏保和 KOReader 自绘屏保并存，正常现象 |
| 能不能去广告 | 不能。去广告属于绕过 Amazon 付费订阅，请自行在账户里退订 |

更多问题与细节见 [进阶说明](docs/advanced.md)。

## 更多文档

- [进阶说明](docs/advanced.md)：命令行全表、工作台各页面、机型尺寸表、路线 A/B、备份机制、名词
- [部署到自己的服务器](docs/server-deploy.md) / [Cloudflare Tunnel](docs/cloudflare-tunnel.md)：用域名在外面访问
- [越狱与 SSH 教程](docs/advanced.md#八相关教程)

## 许可

MIT License。仅用于你自己拥有的、已越狱的设备；不含越狱组件，不提供去广告功能，不分发厂商固件。
