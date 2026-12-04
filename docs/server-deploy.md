# 部署到自己的服务器（东京 VPS）

本文说明如何把工作台真正跑在服务器上，并用自己的域名访问。

## 架构

```
浏览器 → https://kss.你的域名 → 服务器 nginx → 127.0.0.1:8787（kss-server）
                                                        │
                                                        │ ssh 127.0.0.1:2222
                                                        ▼
                                            Kindle 反向隧道（dbclient -R 2222）
                                                        │
                                                        ▼
                                                  家中 Kindle:2222
```

Kindle 在家中局域网，服务器无法直接访问它。因此 Kindle 上已有的 FileBrowser 反向隧道增加了一条 `-R 127.0.0.1:2222:127.0.0.1:2222`，服务器就能像本地一样 SSH 到设备。

## 前置

- 一台 Linux 服务器（本文按 Ubuntu 22.04+），有 root/sudo，已装 nginx、Python 3.10+。
- Kindle 已能通过 SSH 连接，且 FileBrowser+ 的远程隧道在工作（设备端有 `dbclient`）。
- 域名已托管在 Cloudflare 或可添加 A 记录。

## 步骤

### 1. 给 Kindle 隧道加 2222 转发

设备上 `koreader/plugins/filebrowserplus.koplugin/tunnel.lua` 生成 `koreader/tunnel/run.sh`。在 `-R 127.0.0.1:8080:127.0.0.1:80 \` 后加一行：

```
        -R 127.0.0.1:2222:127.0.0.1:2222 \
```

然后重启隧道（杀 `run.sh` 与 `dbclient`，重新执行 `sh run.sh`）。服务器上应能看到 `127.0.0.1:2222` 监听。

### 2. 服务器生成专用密钥并授权到 Kindle

```bash
sudo ssh-keygen -t ed25519 -f /root/.ssh/kss_kindle -N ""
sudo cat /root/.ssh/kss_kindle.pub
```

把公钥追加到设备 `/mnt/us/koreader/settings/SSH/authorized_keys`。验证：

```bash
sudo ssh -p 2222 -i /root/.ssh/kss_kindle root@127.0.0.1 "echo OK"
```

### 3. 上传服务

```bash
sudo mkdir -p /opt/kss
# 把 scripts/kss-server.py、scripts/kss-workbench.html 上传到 /opt/kss
```

### 4. 生成访问密码

```bash
sudo python3 /opt/kss/kss-server.py --set-password
```

或写入 `/opt/kss/.kss/web.json`（含 `public_host` 与 PBKDF2 `password_hash`）。`KSS_HOME=/opt/kss/.kss` 时服务读这个目录。

### 5. systemd

```ini
[Unit]
Description=Kindle Screensaver Workbench
After=network.target

[Service]
WorkingDirectory=/opt/kss
Environment=KSS_HOME=/opt/kss/.kss
Environment=KSS_PUBLIC_HOST=kss.你的域名
ExecStart=/usr/bin/python3 /opt/kss/kss-server.py
Restart=always
User=root

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now kss
```

服务只监听 `127.0.0.1:8787`，由 nginx 对外。

### 6. nginx

```nginx
server {
    listen 80;
    server_name kss.你的域名;
    client_max_body_size 30m;
    location / {
        proxy_pass http://127.0.0.1:8787;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 120s;
        proxy_buffering off;
    }
}
```

```bash
sudo ln -s /etc/nginx/sites-available/kss.conf /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
```

### 7. DNS 与证书

在 Cloudflare（或域名商）添加记录：

| 类型 | 名称 | 内容 | 代理状态 |
|---|---|---|---|
| A | kss | 服务器公网 IP | 先设 **DNS only（灰云）** |

等解析生效（`nslookup kss.你的域名` 返回服务器 IP），再签发证书：

```bash
sudo certbot --nginx -d kss.你的域名
```

证书成功后可把 Cloudflare 代理改回橙云；此时 SSL/TLS 模式选 **Full (strict)**。

### 8. 验证

- `https://kss.你的域名/login` 打开登录页
- 未登录访问 `/` 跳到 `/login`
- 登录后能看到 5 张屏保、固件、路线
- 连续输错 5 次密码锁 15 分钟

## 安全要点

- 服务只绑 `127.0.0.1`；`2222` 隧道也只绑 `127.0.0.1`（`GatewayPorts clientspecified`），不要把设备 SSH 暴露公网。
- 密码 ≥12 位；`/opt/kss/.kss/web.json` 与 `/root/.ssh/kss_kindle` 权限 600。
- 公网只开放只读 + 推送；删除/恢复仍只在命令行。
- Kindle 休眠会让隧道断开，域名能打开但显示设备离线；唤醒后自动重连。
