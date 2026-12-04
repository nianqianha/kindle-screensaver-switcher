# 通过自己的域名访问工作台（Cloudflare Tunnel）

本文说明如何把本机运行的 Kindle 屏保工作台发布到自己的域名。方案使用 Cloudflare Tunnel：家庭电脑主动向外建立连接，不开放路由器端口、不暴露家庭公网 IP，TLS 由 Cloudflare 终止。

> 前置：域名已托管在 Cloudflare（NS 服务器指向 Cloudflare）。完全不懂命令行也能照做，命令逐条复制即可。

## 0. 先理解三件事

1. **服务仍运行在你家这台电脑上**。浏览器 → Cloudflare → 加密隧道 → 你家电脑的 `127.0.0.1:8787`。Kindle 也仍走本机 SSH。
2. **公网必须登录**。本机的一键链接（`?k=...`）只在 `127.0.0.1` 有效；从域名进来一律要求密码。
3. **电脑关机或休眠，域名就打不开**。这是家庭宽带的固有限制。

## 1. 设置访问密码（必做）

双击 `scripts\bats\set-web-password.bat`，按提示输入两次密码（至少 8 位，建议 12 位以上）。密码只以 PBKDF2 哈希保存在 `%USERPROFILE%\.kss\web.json`，不会明文落盘。

也可以在 PowerShell 里运行：

```powershell
python "$env:USERPROFILE\.kss\kss-server.py" --set-password
```

## 2. 安装 cloudflared

任选一种：

```powershell
winget install --id Cloudflare.cloudflared
```

或从 Cloudflare 官方下载 `cloudflared-windows-amd64.exe`，改名为 `cloudflared.exe` 放到 `%LOCALAPPDATA%\Programs\cloudflared\`，并把该目录加入 PATH。

验证：

```powershell
cloudflared --version
```

## 3. 登录并创建隧道

```powershell
cloudflared tunnel login
```

浏览器会打开 Cloudflare，选择你的域名并授权。成功后本地会出现证书文件。

```powershell
cloudflared tunnel create kss
```

记下输出的 Tunnel ID（形如 `6b1f...`），并确认 `%USERPROFILE%\.cloudflared\<TunnelID>.json` 已生成。

## 4. 写配置文件

新建 `%USERPROFILE%\.cloudflared\config.yml`（把两处占位换成你的 Tunnel ID 和域名）：

```yaml
tunnel: <TunnelID>
credentials-file: C:\Users\<你的用户名>\.cloudflared\<TunnelID>.json

ingress:
  - hostname: kss.example.com
    service: http://127.0.0.1:8787
  - service: http_status:404
```

仓库里也有示例：[cloudflared-config.example.yml](cloudflared-config.example.yml)。

## 5. 绑定域名

```powershell
cloudflared tunnel route dns kss kss.example.com
```

这条命令会在 Cloudflare 自动创建一条 CNAME，指向你的隧道。不需要手动加 A 记录。

## 6. 告诉服务你的公网域名

编辑 `%USERPROFILE%\.kss\web.json`，把 `public_host` 改成你的域名（没有这个文件就先跑第 1 步）：

```json
{
  "public_host": "kss.example.com",
  "password_hash": "（第 1 步自动生成，勿手改）"
}
```

也可以用环境变量临时覆盖：

```powershell
$env:KSS_PUBLIC_HOST = "kss.example.com"
```

## 7. 启动

两个窗口，或把 cloudflared 装成服务。

**窗口 A**：双击 `start-workbench.bat`（保持黑色窗口开着）。

**窗口 B**：

```powershell
cloudflared tunnel run kss
```

浏览器打开 `https://kss.example.com`，应出现登录页；输入第 1 步设置的密码即可进入工作台，可查看设备壁纸、裁剪并推送。

想开机自启，用管理员 PowerShell 执行一次：

```powershell
cloudflared service install
```

之后 cloudflared 会随系统启动；工作台本身仍需双击 `start-workbench.bat`（或自行做成计划任务）。

## 8. 安全检查清单

- [ ] 已设置 12 位以上密码，且没有在别处复用
- [ ] `https://你的域名/login` 能打开，未登录直接访问 `/` 会跳到登录页
- [ ] 连续输错 5 次密码会被锁 15 分钟（可在日志看到 429）
- [ ] 本机 `http://127.0.0.1:8787/?k=...` 仍可用（一键链接不受影响）
- [ ] 没有在路由器上把 8787 端口映射到公网（用 Tunnel 就不需要）
- [ ] 如果只给少数人用，可在 Cloudflare 侧再加一层 Access（邮箱验证码），双保险

## 9. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 域名打开 502 | 本机工作台没启动，或端口不是 8787 | 确认黑色窗口在跑；`netstat -ano \| findstr 8787` |
| 打开是 Cloudflare 错误 1033 | 隧道没运行 | 重新 `cloudflared tunnel run kss`，或检查服务状态 |
| 登录后仍跳回登录页 | 浏览器禁用了 Cookie，或访问的是 http 而非 https | 用 `https://`；允许该站点 Cookie |
| 提示"服务端未设置密码" | 第 1 步没做 | 运行 `set-web-password.bat` |
| 推送很慢或失败 | 设备睡眠/不在同一 Wi-Fi | 按电源键唤醒 Kindle，重试 |
| 想临时关掉公网 | 停掉 cloudflared 即可 | `cloudflared tunnel run` 窗口 Ctrl+C，或停服务 |

## 10. 卸载

```powershell
cloudflared service uninstall
cloudflared tunnel delete kss
```

再在 Cloudflare DNS 里删掉那条 CNAME 即可。工作台本机功能不受影响。
