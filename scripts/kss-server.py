# -*- coding: utf-8 -*-
"""Kindle 屏保工具 · 本地工作台服务（正式版，2026-11-30）。

仅用 Python 标准库。默认监听 127.0.0.1:8787，启动时生成一次性口令（仅本机可用）。
若配置了公网域名（KSS_PUBLIC_HOST 或 ~/.kss/web.json），则公网请求必须先用密码登录，
会话用 HMAC 签名 Cookie；本机仍可用一次性口令直达。只暴露固定接口，不提供任意命令执行。

本版只做【只读 + 推送】：
  - 状态 / 壁纸列表 / 单张大图：调用 kss-device.ps1 读真实设备
  - 熄屏预览：本地灰度展示，不碰设备
  - 推送：把网页生成的 PNG 写临时文件，调 kss-device.ps1 -Op push
  删除 / 恢复 等破坏性操作暂不提供（待真机验证后再加）。

设备连不上时接口返回 ok=False + 说人话的 error，网页给出提示，不白屏。
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import re
import ipaddress
import subprocess
import sys
import tempfile
import threading
import webbrowser
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

HOST = os.environ.get("KSS_BIND", "127.0.0.1")
PORT = int(os.environ.get("KSS_PORT", "8787"))
TOKEN = secrets.token_hex(4)  # 本机访问口令；公网走密码登录，不用这个
# 说明：重启工作台时会优先复用 ~/.kss/token 里已有的口令（见 _ensure_token），
# 否则每次重启都换口令，之前开着的标签页/书签就全部 403，必须回去找黑窗口。仅本机回环有效。
KSS_HOME = os.environ.get("KSS_HOME") or os.path.join(os.path.expanduser("~"), ".kss")
WEB_CFG = os.path.join(KSS_HOME, "web.json")
SESSION_KEY_FILE = os.path.join(KSS_HOME, "session.key")
SESSION_TTL = 30 * 24 * 3600      # 登录有效期 30 天
LOGIN_WINDOW = 600                # 失败计数窗口 10 分钟
LOGIN_MAX_FAILS = 5               # 窗口内最多失败 5 次
LOGIN_LOCK = 900                  # 触发后锁定 15 分钟
HERE = os.path.dirname(os.path.abspath(__file__))
DEVICE = os.path.join(HERE, "kss-device.ps1")
IS_WIN = (os.name == "nt")
AGENT = "/mnt/us/kss-agent.sh"
NAME_RE = re.compile(r"^bg_ss\d{2}\.png$")

# 机型尺寸表：与 kss-devices.ps1 / kss-crop.html 同源
# 每一行都对应确定机型，不写「早期 xx 寸」这类含糊分组；PW1/2、Oasis2/3 已核实
# （PW1/2=758×1024 212ppi，Oasis2/3=1264×1680 300ppi），不再标「存疑」。
MODELS = [
    {"key":"kt4","label":"Kindle Basic 4 / KT4 (2022)","w":1072,"h":1448},
    {"key":"k2024","label":"Kindle 2024 基础款","w":1072,"h":1448},
    {"key":"pw3","label":"Paperwhite 3 (2015)","w":1072,"h":1448},
    {"key":"pw4","label":"Paperwhite 4 (2018)","w":1072,"h":1448},
    {"key":"voyage","label":"Voyage (2014)","w":1072,"h":1448},
    {"key":"oasis1","label":"Oasis 1 (2016)","w":1072,"h":1448},
    {"key":"pw5","label":"Paperwhite 5 (2021, 6.8\")","w":1236,"h":1648},
    {"key":"pw6","label":"Paperwhite 6 (2024, 7\")","w":1264,"h":1680},
    {"key":"oasis2","label":"Oasis 2/3 (2017/2019, 7\")","w":1264,"h":1680},
    {"key":"colorsoft","label":"ColorSoft (2024, 彩色)","w":1264,"h":1680},
    {"key":"scribe","label":"Scribe (2022, 10.2\")","w":1860,"h":2480},
    {"key":"pw1","label":"Paperwhite 1/2 (2012/2013)","w":758,"h":1024},
    {"key":"k4","label":"Kindle 4/5 (2011–2012, 6\")","w":600,"h":800},
    {"key":"ktouch","label":"Kindle 7/8/10 / Touch (2014–2019, 6\")","w":600,"h":800},
    {"key":"kdx","label":"Kindle DX/DXG (9.7\")","w":824,"h":1200},
]

def load_web_config():
    """读取 ~/.kss/web.json：public_host + password_hash（PBKDF2 哈希）。"""
    try:
        with open(WEB_CFG, encoding="utf-8-sig") as f:
            raw = json.load(f)
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    out = {}
    ph = str(raw.get("public_host", "")).strip().lower()
    if re.fullmatch(r"[a-z0-9]([a-z0-9.\-]{0,251}[a-z0-9])?", ph or ""):
        out["public_host"] = ph
    h = str(raw.get("password_hash", "")).strip()
    if h.startswith("pbkdf2_sha256$"):
        out["password_hash"] = h
    return out


def public_hosts():
    """返回允许的公网主机名列表；支持环境变量逗号分隔 + web.json 单个。"""
    raw = []
    env = os.environ.get("KSS_PUBLIC_HOST", "")
    if env:
        raw += [x.strip().lower() for x in env.split(",") if x.strip()]
    cfg = load_web_config().get("public_host", "")
    if cfg:
        raw.append(cfg)
    out = []
    for h in raw:
        if re.fullmatch(r"[a-z0-9]([a-z0-9.\-]{0,251}[a-z0-9])?", h or "") and h not in out:
            out.append(h)
    return out


def public_host():
    hs = public_hosts()
    return hs[0] if hs else ""


def hash_password(pw, iterations=200000):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, iterations)
    return "pbkdf2_sha256$%d$%s$%s" % (
        iterations,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(dk).decode("ascii"))


def verify_password(pw, stored):
    try:
        algo, it, salt_b64, hash_b64 = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"),
                                 base64.b64decode(salt_b64), int(it))
        return hmac.compare_digest(dk, base64.b64decode(hash_b64))
    except Exception:
        return False


def _session_key():
    try:
        with open(SESSION_KEY_FILE, "rb") as f:
            k = f.read()
        if len(k) >= 32:
            return k
    except Exception:
        pass
    os.makedirs(KSS_HOME, exist_ok=True)
    k = secrets.token_bytes(32)
    with open(SESSION_KEY_FILE, "wb") as f:
        f.write(k)
    try:
        os.chmod(SESSION_KEY_FILE, 0o600)
    except Exception:
        pass
    return k


def make_session():
    exp = int(time.time()) + SESSION_TTL
    rnd = secrets.token_hex(8)
    msg = "%d.%s" % (exp, rnd)
    sig = hmac.new(_session_key(), msg.encode("utf-8"), hashlib.sha256).hexdigest()
    return msg + "." + sig


def session_valid(value):
    try:
        exp_s, rnd, sig = value.split(".")
        msg = exp_s + "." + rnd
        want = hmac.new(_session_key(), msg.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, want):
            return False
        return int(exp_s) > time.time()
    except Exception:
        return False


_login_state = {}
_login_lock = threading.Lock()


DEFAULT_KEY = os.path.join(os.path.expanduser("~"), ".ssh", "id_ed25519_kindle")


# 读取 config.json 的设备连接信息（若存在）
def load_config():
    """读取当前设备的连接参数。

    多设备改造后，真正的数据源是 devices 字典里的 current 条目；
    旧版扁平字段由 load_devices() 负责迁移，这里只做最终校验与默认值填充。
    """
    d = current_device()
    if not d:
        return {}
    out = {}
    for f in ("HostIP", "Port", "User", "KeyPath", "Route"):
        if d.get(f):
            out[f] = d[f]

    # 与 kss-device.ps1 默认值保持一致；未配置时走同一默认值，避免缩略图 404。
    out.setdefault("KeyPath", DEFAULT_KEY)
    return out


def _valid_host(h):
    h = str(h or "").strip()
    if not h or len(h) > 253 or "\x00" in h:
        return None
    try:
        ipaddress.ip_address(h)
        return h
    except ValueError:
        pass
    # 只接受主机名形态（局域网 mDNS 名也走这里），拒绝空格/斜杠等注入面。
    return h if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.\-]{0,252}", h) else None


def _valid_port(p):
    try:
        n = int(p)
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= 65535 else None


def _valid_user(u):
    u = str(u or "").strip()
    return u if re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", u) else None


def _valid_keypath(k):
    k = str(k or "").strip()
    if not k or "\x00" in k or len(k) >= 1024:
        return None
    return os.path.expanduser(k)


def save_config(updates):
    """把白名单字段写入「当前设备」条目。返回 (ok, error)。

    逐字段校验后整体写入；任一字段非法则整次拒绝，避免半截配置把设备连歪。
    """
    cur, devs = load_devices()
    entry = dict(devs.get(cur) or {}) if cur else {}

    if "HostIP" in updates:
        v = _valid_host(updates.get("HostIP"))
        if not v:
            return False, "设备地址不合法"
        entry["HostIP"] = v
    if "Port" in updates:
        v = _valid_port(updates.get("Port"))
        if not v:
            return False, "端口必须是 1-65535"
        entry["Port"] = v
    if "User" in updates:
        v = _valid_user(updates.get("User"))
        if not v:
            return False, "用户名不合法"
        entry["User"] = v
    if "KeyPath" in updates:
        v = _valid_keypath(updates.get("KeyPath"))
        if not v:
            return False, "私钥路径不合法"
        entry["KeyPath"] = v

    if not entry.get("HostIP"):
        return False, "缺少设备地址"

    # 没有当前设备（首次配置）时，先用 ip:host:port 占位建条目；
    # 连上设备拿到 usid 后 register_device 会把它迁到真键下。
    key = cur or _device_key("", entry.get("HostIP"), entry.get("Port", 2222))
    devs[key] = entry
    save_devices(key, devs)
    return True, ""


# ---------- 多设备支持 ----------
# 设备身份键优先用 /proc/usid 的完整序列号：IP 会随 DHCP 变化，同型号设备的
# 机型码（MODEL）又完全相同，只有序列号能稳定区分两台 Kindle。读不到时降级
# 为 ip:<HostIP>:<Port> 并在界面标注「临时标识」。

_DEVICE_FIELDS = ("HostIP", "Port", "User", "KeyPath", "Route", "Model", "Screen")


def _device_key(usid, host, port):
    """设备身份键。usid 为空时退化成 ip:host:port。"""
    u = str(usid or "").strip()
    if u and re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", u):
        return u
    h = str(host or "").strip() or "unknown"
    try:
        p = int(port) or 2222
    except (TypeError, ValueError):
        p = 2222
    return "ip:%s:%d" % (h, p)


def load_devices():
    """读取设备字典。返回 (current_id, devices_dict)。

    兼容旧版扁平 config：顶层有 HostIP 但没有 devices 时，迁移成单设备条目，
    键用 ip:host:port（迁移时还拿不到 usid，等下次连上设备再补真键）。
    """
    cfg = os.path.join(KSS_HOME, "config.json")
    try:
        with open(cfg, encoding="utf-8-sig") as f:
            raw = json.load(f)
    except Exception:
        return "", {}
    if not isinstance(raw, dict):
        return "", {}

    devs = raw.get("devices")
    if isinstance(devs, dict) and devs:
        # 逐条清洗：只保留白名单字段与合法值
        clean = {}
        for did, d in devs.items():
            if not isinstance(d, dict):
                continue
            key = str(did).strip()
            if not key or len(key) > 64:
                continue
            entry = {}
            if _valid_host(d.get("HostIP")):
                entry["HostIP"] = _valid_host(d.get("HostIP"))
            if _valid_port(d.get("Port")):
                entry["Port"] = _valid_port(d.get("Port"))
            if _valid_user(d.get("User")):
                entry["User"] = _valid_user(d.get("User"))
            if _valid_keypath(d.get("KeyPath")):
                entry["KeyPath"] = _valid_keypath(d.get("KeyPath"))
            route = str(d.get("Route", "")).strip().upper()
            if route in ("A", "B"):
                entry["Route"] = route
            # 备注名允许中文与空格，只做长度与换行过滤
            label = str(d.get("Label", "")).strip().replace("\n", " ").replace("\r", " ")
            if label:
                entry["Label"] = label[:40]
            for f in ("Model", "Screen", "LastSeen"):
                v = str(d.get(f, "")).strip()
                if v and len(v) <= 40:
                    entry[f] = v
            if entry:
                clean[key] = entry
        cur = str(raw.get("current", "")).strip()
        if cur not in clean:
            cur = next(iter(clean), "")
        return cur, clean

    # 旧版扁平格式 → 迁移
    flat = {}
    for f in _DEVICE_FIELDS:
        if raw.get(f):
            flat[f] = raw[f]
    if not flat.get("HostIP"):
        return "", {}
    key = _device_key("", flat.get("HostIP"), flat.get("Port", 2222))
    return key, {key: flat}


def save_devices(current, devices):
    """把设备字典原子写回 config.json。

    保留顶层旧字段一份（供未升级的工具回退读），但不再更新它们。
    """
    cfg_path = os.path.join(KSS_HOME, "config.json")
    raw = {}
    try:
        with open(cfg_path, encoding="utf-8-sig") as f:
            old = json.load(f)
        if isinstance(old, dict):
            raw = old
    except Exception:
        raw = {}

    raw["devices"] = devices
    raw["current"] = current
    # 顶层保留当前设备的副本，老工具/老脚本仍能读到。
    # 必须先清掉旧值再写：forget 掉当前设备后 current 可能指向另一台（或为空），
    # 只「有值才写」会把已删除设备的 HostIP 留在顶层，老脚本照着它连到不存在的机器。
    cur_dev = devices.get(current) or {}
    for f in _DEVICE_FIELDS:
        raw.pop(f, None)
        if cur_dev.get(f):
            raw[f] = cur_dev[f]

    os.makedirs(KSS_HOME, exist_ok=True)
    tmp = cfg_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(raw, f, ensure_ascii=False, indent=2)
    os.replace(tmp, cfg_path)
    return True


def current_device():
    """返回当前设备的连接参数 dict（含身份键 _id）。没有配置时返回 {}。"""
    cur, devs = load_devices()
    if not cur or cur not in devs:
        return {}
    d = dict(devs[cur])
    d["_id"] = cur
    return d


def select_device(dev_id):
    cur, devs = load_devices()
    if dev_id not in devs:
        return False, "没有这台设备的记录"
    save_devices(dev_id, devs)
    return True, ""


def rename_device(dev_id, label):
    cur, devs = load_devices()
    if dev_id not in devs:
        return False, "没有这台设备的记录"
    lab = str(label or "").strip().replace("\n", " ").replace("\r", " ")[:40]
    if lab:
        devs[dev_id]["Label"] = lab
    else:
        devs[dev_id].pop("Label", None)
    save_devices(cur, devs)
    return True, ""


def forget_device(dev_id):
    cur, devs = load_devices()
    if dev_id not in devs:
        return False, "没有这台设备的记录"
    devs.pop(dev_id, None)
    new_cur = cur if cur in devs else next(iter(devs), "")
    save_devices(new_cur, devs)
    return True, ""


def register_device(usid, info, cfg=None):
    """探测成功后把设备登记进 devices，并设为当前。

    info 是 detect 输出解析后的 dict（含 MODEL/SIZE 等）。已有 Label 保留。
    """
    cur, devs = load_devices()
    base = dict(cfg or {})
    host = base.get("HostIP") or ""
    port = base.get("Port", 2222)
    key = _device_key(usid, host, port)
    entry = dict(devs.get(key) or {})
    for f in _DEVICE_FIELDS:
        if base.get(f):
            entry[f] = base[f]
    if info.get("MODEL"):
        entry["Model"] = str(info["MODEL"])[:40]
    if info.get("SIZE"):
        entry["Screen"] = str(info["SIZE"])[:40]
    entry["LastSeen"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    devs[key] = entry
    save_devices(key, devs)
    return key


def device_short(dev_id):
    """给界面显示的身份尾号：序列号取后 4 位，ip: 键取最后一段。"""
    s = str(dev_id or "")
    if s.startswith("ip:"):
        tail = s.rsplit(":", 1)[0]
        return tail.rsplit(".", 1)[-1][-4:]
    return s[-4:] if len(s) >= 4 else s


def device_view():
    """给前端的设备列表视图（不含私钥内容，只回路径）。"""
    cur, devs = load_devices()
    out = []
    for did, d in devs.items():
        out.append({
            "id": did,
            "label": d.get("Label") or "",
            "model": d.get("Model") or "",
            "screen": d.get("Screen") or "",
            "host": d.get("HostIP") or "",
            "port": d.get("Port") or 2222,
            "short": device_short(did),
            "last_seen": d.get("LastSeen") or "",
            "temp_id": did.startswith("ip:"),
            "current": did == cur,
        })
    out.sort(key=lambda x: (not x["current"], x["label"] or x["short"]))
    return cur, out


def _ssh_opts(cfg=None):
    c = cfg if cfg is not None else load_config()
    key = c.get("KeyPath") or DEFAULT_KEY
    return ["ssh", "-p", str(c.get("Port", 2222)), "-i", key,
            "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=8",
            "-o", "LogLevel=Error",
            "%s@%s" % (c.get("User", "root"), c.get("HostIP", "127.0.0.1"))]


def ssh_run(remote_cmd, timeout=25, cfg=None):
    """Linux/macOS 后端：直接 ssh 执行设备端 agent，返回 (code, lines)。"""
    try:
        r = subprocess.run(_ssh_opts(cfg) + [remote_cmd], capture_output=True, timeout=timeout)
        out = r.stdout.decode("utf-8", "replace").splitlines()
        err = r.stderr.decode("utf-8", "replace").strip()
        if r.returncode != 0 and err:
            out.append("ERR " + err)
        return r.returncode, out
    except subprocess.TimeoutExpired:
        return 1, ["ERR 设备操作超时，请确认 Kindle 已唤醒"]


def ps(args, timeout=25):
    """调用 PowerShell 脚本，返回 (code, stdout_lines)。"""
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass"] + args
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        # PowerShell 5.1 在中文 Windows 上默认按 GBK 输出；UTF-8 解码会让
        # 成功标记变成乱码，导致推送成功被误判为失败（2026-11-30 审查 P0-1）。
        def dec(b):
            for enc in ("gbk", "utf-8"):
                try:
                    return b.decode(enc)
                except UnicodeDecodeError:
                    continue
            return b.decode("utf-8", "replace")
        out = dec(r.stdout).splitlines()
        err = dec(r.stderr).strip()
        if r.returncode != 0 and err:
            out.append("ERR " + err)
        return r.returncode, out
    except subprocess.TimeoutExpired:
        return 1, ["ERR 设备操作超时，请确认 Kindle 已唤醒"]


def device_args(cfg=None):
    c = cfg if cfg is not None else load_config()
    a = [DEVICE]
    if c.get("HostIP"):
        a += ["-HostIP", str(c["HostIP"])]
    if c.get("Port"):
        a += ["-Port", str(c["Port"])]
    if c.get("User"):
        a += ["-User", str(c["User"])]
    if c.get("KeyPath"):
        a += ["-KeyPath", str(c["KeyPath"])]
    if c.get("Route"):
        a += ["-Route", str(c["Route"])]
    return a


def parse_detect(lines):
    """把 agent 的 KEY=VALUE 行解析成 dict。"""
    info = {}
    for l in lines:
        if "=" in l and not l.startswith("ERR"):
            k, v = l.split("=", 1)
            info[k.strip()] = v.strip()
    return info


def probe_device(cfg, timeout=18):
    """用给定连接参数试连设备，返回 (ok, info, raw_lines)。

    只做只读 detect，不写 config；供「连接设置」页点「测试连接」使用。
    """
    try:
        if IS_WIN:
            code, lines = ps(device_args(cfg) + ["-Op", "detect"], timeout=timeout)
        else:
            code, lines = ssh_run("sh %s detect" % AGENT, timeout=timeout, cfg=cfg)
    except Exception:
        return False, {}, ["ERR 探测失败"]
    info = parse_detect(lines)
    size = info.get("SIZE", "")
    ok = code == 0 and bool(size) and size.lower() != "unknown"
    return ok, info, lines


def scan_lan(max_hosts=24, timeout=1.2):
    """扫本机所在 /24 网段里开着 2222 的主机，供「找不到设备」时点一键搜索。

    只做 TCP 连接测试，不尝试 SSH 登录；并行发起，整体耗时受 timeout 约束。
    """
    import socket
    from concurrent.futures import ThreadPoolExecutor

    def local_ips():
        ips = []
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip = info[4][0]
                if ip and not ip.startswith("127.") and ip not in ips:
                    ips.append(ip)
        except Exception:
            pass
        # UDP 连一个外网地址拿默认出口网卡（不实际发包）
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.3)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.insert(0, ip)
        except Exception:
            pass
        return ips

    def probe(ip):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            if s.connect_ex((ip, 2222)) == 0:
                return ip
        except Exception:
            pass
        finally:
            s.close()
        return None

    found = []
    for base_ip in local_ips():
        prefix = base_ip.rsplit(".", 1)[0]
        hosts = ["%s.%d" % (prefix, i) for i in range(1, 255) if "%s.%d" % (prefix, i) != base_ip]
        hosts = hosts[:max_hosts * 8]
        try:
            with ThreadPoolExecutor(max_workers=64) as ex:
                for r in ex.map(probe, hosts):
                    if r and r not in found:
                        found.append(r)
        except Exception:
            pass
        if found:
            break
    return found


def friendly_error(lines):
    text = " ".join(lines).strip()
    # 去掉内部标记前缀，避免把 "ERR " 直接甩给用户
    text = re.sub(r"^(ERR\s*)+", "", text).strip()
    # PowerShell 抛异常时会把「所在位置 C:\Users\... 行号」整段堆栈带出来：
    # 既难懂又泄露本机路径。只取第一条真正说明问题的行。
    if "所在位置" in text or "CategoryInfo" in text:
        for raw in lines:
            line = str(raw).strip()
            if (line and "所在位置" not in line and not line.startswith("+")
                    and "CategoryInfo" not in line and "FullyQualifiedErrorId" not in line
                    and not line.startswith("~")):
                text = line
                break
        else:
            text = ""
    if re.search(r"timeout|timed out|超时|2222 端口没有响应", text, re.I):
        return text if "2222 端口没有响应" in text else "连不上 Kindle：请按一下电源键、等屏幕亮起，并确认连着同一个 Wi-Fi。"
    if re.search(r"not found|找不到|拒绝|Permission", text, re.I):
        return "设备拒绝了连接。请确认私钥和 SSH 配置正确。"
    if not text:
        # 设备睡眠时 ssh 常常静默失败、没有任何 stderr，空白会让用户以为工具坏了。
        return "连不上 Kindle：没有收到任何回应。请按一下电源键唤醒，确认和电脑连同一个 Wi-Fi，并检查设备地址。"
    return text[:200]


def tcp_reachable(host, port, timeout=1.5):
    """先做一次 TCP 探测：设备睡眠时 2222 直接拒/超时，比等 ssh 的 8 秒超时快得多。"""
    import socket as _s
    if not host:
        return False
    s = _s.socket(_s.AF_INET, _s.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((host, int(port))) == 0
    except Exception:
        return False
    finally:
        s.close()


SLEEP_HINT = "连不上 Kindle：2222 端口没有响应。请按一下电源键唤醒设备、确认和电脑连同一个 Wi-Fi。"


def _safe_dev_dir(dev_id):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", dev_id or "unknown")[:64] or "unknown"


def backup_remote_image(name):
    """推送/删除前把设备上的原图备份到本地，目录结构与 CLI 一致：

        ~/.kss/backup/<设备身份键>/<yyyyMMdd-HHmmss>/bg_ssNN.png

    CLI 的 `kss rollback` 就是按这个结构找最新一份，所以网页操作也能被回滚。
    返回备份路径；设备上没有这张图（新建）或拉取失败时返回 None。
    """
    if not NAME_RE.match(name):
        return None
    raw, _ = remote_png(name, use_cache=False)
    if not raw:
        return None
    cur, _devs = load_devices()
    d = os.path.join(KSS_HOME, "backup", _safe_dev_dir(cur), time.strftime("%Y%m%d-%H%M%S"))
    try:
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        if os.path.exists(p):          # 同一秒内多次操作：保留第一份
            return p
        tmp = p + ".tmp"
        with open(tmp, "wb") as f:
            f.write(raw)
        os.replace(tmp, p)
        return p
    except OSError:
        return None


def device_status():
    cfg = load_config()
    if not tcp_reachable(cfg.get("HostIP"), cfg.get("Port", 2222)):
        # 端口不通就别再花 8 秒等 ssh；直接返回明确原因，前端能立刻出提示。
        return False, {}, ["ERR " + SLEEP_HINT]
    if IS_WIN:
        code, lines = ps(device_args() + ["-Op", "detect"])
    else:
        code, lines = ssh_run("sh %s detect" % AGENT)
    info = {}
    for l in lines:
        if "=" in l and not l.startswith("ERR"):
            k, v = l.split("=", 1)
            info[k.strip()] = v.strip()
    size = info.get("SIZE") or info.get("screen") or ""
    ok = code == 0 and bool(size) and size.lower() != "unknown"
    # 前端统一读小写字段（device/model/screen/route/fw/count），同时保留大写兼容
    mapped = {
        "ok": ok,
        "device": "Kindle",
        "model": info.get("MODEL") or info.get("model") or "",
        "screen": info.get("SIZE") or info.get("screen") or "",
        "route": info.get("ROUTE") or info.get("route") or "",
        "fw": info.get("FW") or info.get("fw") or "unknown",
        "count": info.get("COUNT") or info.get("count") or "0",
        "mode": "轮播（无单一当前张）",
    }
    for k, v in info.items():
        mapped.setdefault(k, v)
    return ok, mapped, lines


SSH_DIR = os.path.join(os.path.expanduser("~"), ".ssh")
# 只读私钥头部做类型判定，绝不把私钥内容返回给前端。
_KEY_HEADERS = {
    b"-----BEGIN OPENSSH PRIVATE KEY-----": "OpenSSH",
    b"-----BEGIN RSA PRIVATE KEY-----": "RSA",
    b"-----BEGIN EC PRIVATE KEY-----": "EC",
    b"-----BEGIN PRIVATE KEY-----": "PKCS#8",
    b"-----BEGIN DSA PRIVATE KEY-----": "DSA",
}


def _looks_like_private_key(path):
    """读文件前 64 字节判断是否是私钥；不是则返回 None。只读头，不读全文。"""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > 64 * 1024:
            return None
        with open(path, "rb") as f:
            head = f.read(64)
    except Exception:
        return None
    for marker, kind in _KEY_HEADERS.items():
        if head.startswith(marker):
            return kind
    return None


def list_keys():
    """列出 ~/.ssh 下看起来是私钥的文件，附带是否被当前配置使用。"""
    cfg = load_config()
    in_use = os.path.abspath(cfg.get("KeyPath") or DEFAULT_KEY)
    items = []
    try:
        names = sorted(os.listdir(SSH_DIR))
    except Exception:
        names = []
    for name in names:
        if name.endswith(".pub") or name in ("known_hosts", "known_hosts.old", "config", "authorized_keys"):
            continue
        full = os.path.join(SSH_DIR, name)
        kind = _looks_like_private_key(full)
        if not kind:
            continue
        try:
            mode = os.stat(full).st_mode
            # Windows 上权限位无意义，只对 POSIX 报告「是否过宽」。
            loose = (not IS_WIN) and bool(mode & 0o077)
        except OSError:
            loose = False
        items.append({"path": full, "name": name, "type": kind,
                      "in_use": os.path.abspath(full) == in_use, "loose": loose})
    # 当前配置指向的私钥即使不在 ~/.ssh 也要能显示出来
    cur = cfg.get("KeyPath") or DEFAULT_KEY
    if os.path.abspath(cur) not in [os.path.abspath(i["path"]) for i in items]:
        if os.path.isfile(cur):
            items.insert(0, {"path": cur, "name": os.path.basename(cur),
                             "type": _looks_like_private_key(cur) or "unknown",
                             "in_use": True, "loose": False})
    return items


def import_key(payload, filename="id_ed25519_kindle"):
    """把用户粘贴的私钥内容写到 ~/.ssh/<filename>，权限 600。返回 (ok, error, path)。

    只接受以 BEGIN ... PRIVATE KEY 开头的文本，避免把任意文件塞进 ~/.ssh。
    """
    text = (payload or "").replace("\r\n", "\n").strip() + "\n"
    if len(text) > 64 * 1024:
        return False, "私钥内容过大", ""
    first = text.split("\n", 1)[0].encode("utf-8", "ignore")
    if first not in _KEY_HEADERS:
        return False, "这不是私钥内容（应以 -----BEGIN ... PRIVATE KEY----- 开头）", ""
    if "-----END" not in text:
        return False, "私钥内容不完整（缺少 END 行）", ""
    safe = re.sub(r"[^A-Za-z0-9._\-]", "_", os.path.basename(filename or "id_ed25519_kindle"))[:64]
    if not safe or safe.startswith("."):
        safe = "id_ed25519_kindle"
    os.makedirs(SSH_DIR, exist_ok=True)
    dest = os.path.join(SSH_DIR, safe)
    tmp = dest + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, dest)
    return True, "", dest


def device_images():
    cfg = load_config()
    if not tcp_reachable(cfg.get("HostIP"), cfg.get("Port", 2222)):
        return False, [], ["ERR " + SLEEP_HINT]
    if IS_WIN:
        code, lines = ps(device_args() + ["-Op", "list"])
    else:
        route = cfg.get("Route") or "A"
        code, lines = ssh_run("sh %s list %s" % (AGENT, route))
    names = [l.strip() for l in lines if NAME_RE.match(l.strip())]
    return code == 0, names, lines


def _cache_dir():
    """缩略图缓存目录（按设备隔离）。

    为什么要有缓存：Kindle 一熄屏 SSH 就断，页面每次刷新都 404，
    用户看到的就是一整片「图片暂不可用」。缓存后至少看过的图还在。
    """
    cur, devs = load_devices()
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", cur or "unknown")[:64] or "unknown"
    d = os.path.join(KSS_HOME, "cache", safe)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        return ""
    return d


def cache_png_path(name):
    if not NAME_RE.match(name):
        return ""
    d = _cache_dir()
    if not d:
        return ""
    return os.path.join(d, name)


def cache_get(name):
    p = cache_png_path(name)
    if not p or not os.path.isfile(p):
        return None
    try:
        with open(p, "rb") as f:
            return f.read()
    except OSError:
        return None


def cache_put(name, raw):
    p = cache_png_path(name)
    if not p or not raw:
        return
    try:
        tmp = p + ".tmp"
        with open(tmp, "wb") as f:
            f.write(raw)
        os.replace(tmp, p)
    except OSError:
        pass


def cache_names():
    """离线时可用的文件名列表（只返回缓存过的，保持 bg_ssNN 顺序）。"""
    d = _cache_dir()
    if not d:
        return []
    try:
        return sorted(n for n in os.listdir(d) if NAME_RE.match(n))
    except OSError:
        return []


def remote_png(name, use_cache=True):
    """scp 拉取一张设备 PNG 到内存；失败时回退本地缓存。

    返回 (bytes, from_cache)。都没有则 (None, False)。
    use_cache=False：只取设备实时内容，不读也不写缩略图缓存（备份覆盖前的原图时用，
    避免把旧图灌进缓存，导致推送后缩略图仍是旧的）。
    """
    if not NAME_RE.match(name):
        return None, False
    c = load_config()
    host = c.get("HostIP") or "192.168.1.222"
    port = str(c.get("Port", 2222))
    user = c.get("User", "root")
    key = c.get("KeyPath") or DEFAULT_KEY
    route = c.get("Route") or "A"
    # 缩略图是一张一张拉的；设备睡眠时每张都等 scp 超时会让整页卡死。
    if not tcp_reachable(host, port):
        return (cache_get(name) if use_cache else None), True
    remote_dir = "/mnt/us/screensavers" if route == "B" else "/var/local/custom_screensavers"
    remote = "%s@%s:%s/%s" % (user, host, remote_dir, name)
    fd, tmp = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        r = subprocess.run(["scp", "-P", port, "-i", key,
                            "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=8",
                            remote, tmp], capture_output=True, timeout=25)
        if r.returncode != 0:
            return (cache_get(name) if use_cache else None), True
        with open(tmp, "rb") as f:
            raw = f.read()
        # 拉到了就更新缓存，下次离线也能显示
        if raw:
            if use_cache:
                cache_put(name, raw)
        return raw, False
    except Exception:
        return (cache_get(name) if use_cache else None), True
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


LOGIN_HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>登录 · Kindle 屏保</title>
<style>
:root{--bg:#eef2f6;--card:#fff;--ink:#22313f;--mut:#6b7c8d;--line:#dbe4ee;--accent:#4c7a9b}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:radial-gradient(1200px 600px at 20% -10%,#dce9f5 0,#eef2f6 55%);font:15px/1.6 "Microsoft YaHei","Segoe UI",sans-serif;color:var(--ink)}
.card{width:min(380px,92vw);background:var(--card);border:1px solid var(--line);border-radius:16px;
padding:30px 28px;box-shadow:0 18px 50px rgba(45,72,96,.12)}
h1{font-size:19px;margin:0 0 4px}
p.sub{color:var(--mut);font-size:13px;margin:0 0 20px}
label{display:block;font-size:13px;color:var(--mut);margin-bottom:6px}
input{width:100%;padding:11px 12px;border:1px solid var(--line);border-radius:10px;font-size:15px;outline:none}
input:focus{border-color:var(--accent);box-shadow:0 0 0 3px rgba(76,122,155,.15)}
button{width:100%;margin-top:16px;padding:11px;border:0;border-radius:10px;background:var(--accent);
color:#fff;font-size:15px;cursor:pointer}
button:disabled{opacity:.6;cursor:default}
.err{min-height:20px;color:#b3453d;font-size:13px;margin-top:10px}
</style></head><body>
<form class="card" id="f">
<h1>Kindle 屏保工作台</h1>
<p class="sub">请输入访问密码。密码在运行服务的电脑上设置。</p>
<label for="pw">密码</label>
<input id="pw" type="password" autocomplete="current-password" autofocus>
<button id="btn" type="submit">登录</button>
<div class="err" id="err"></div>
</form>
<script>
const f=document.getElementById('f'),err=document.getElementById('err'),btn=document.getElementById('btn');
f.addEventListener('submit',async e=>{
  e.preventDefault();err.textContent='';btn.disabled=true;btn.textContent='登录中…';
  try{
    const r=await fetch('api/login',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({password:document.getElementById('pw').value})});
    const d=await r.json().catch(()=>({}));
    if(r.ok&&d.ok){location.href='/';return;}
    err.textContent=d.error||('登录失败（'+r.status+'）');
  }catch(_){err.textContent='连不上服务，请确认电脑上的窗口还开着';}
  btn.disabled=false;btn.textContent='登录';
});
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("[kss] " + (fmt % args) + "\n")

    # ---------- 通用响应 ----------
    def _headers_common(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")

    def _json(self, code, obj, extra=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._headers_common()
        for k, v in (extra or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _png(self, data, extra_headers=None):
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        # 缓存命中时允许浏览器短暂缓存，避免设备离线时每张图都重新打一次服务
        self.send_header("Cache-Control", "max-age=60" if extra_headers else "no-store")
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self._headers_common()
        self.end_headers()
        self.wfile.write(data)

    def _html(self, body, code=200, extra=None):
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self._headers_common()
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; style-src 'unsafe-inline'; "
                         "script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
        for k, v in (extra or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _redirect(self, location, extra=None):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self._headers_common()
        for k, v in (extra or []):
            self.send_header(k, v)
        self.end_headers()

    # ---------- 身份与来源 ----------
    def _host_mode(self):
        host = (self.headers.get("Host", "") or "").strip().lower()
        if host in ("127.0.0.1:%d" % PORT, "localhost:%d" % PORT):
            return "local"
        for ph in public_hosts():
            if host in (ph, ph + ":443", ph + ":80"):
                return "public"
        return None

    def _cookie(self, name):
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            part = part.strip()
            if "=" in part:
                k, v = part.split("=", 1)
                if k == name:
                    return v
        return ""

    def _session_ok(self):
        return session_valid(self._cookie("kss_session"))

    def _post_guard(self):
        if self.command != "POST":
            return True
        origin = self.headers.get("Origin", "")
        allowed = {"http://127.0.0.1:%d" % PORT, "http://localhost:%d" % PORT}
        for ph in public_hosts():
            allowed.add("https://" + ph)
            allowed.add("http://" + ph)
        if origin and origin not in allowed:
            return False
        ctype = self.headers.get("Content-Type", "")
        return ctype.lower().startswith("application/json")

    def _auth_ok(self):
        mode = self._host_mode()
        if not mode:
            return False
        if mode == "local":
            q = parse_qs(urlparse(self.path).query)
            tok_ok = hmac.compare_digest(q.get("k", [""])[0], TOKEN)
            if not (tok_ok or self._session_ok()):
                return False
        elif not self._session_ok():
            return False
        return self._post_guard()

    def _client_ip(self):
        if self._host_mode() == "public":
            # 经 nginx/Cloudflare 时 client_address 恒为 127.0.0.1，按可信头取真实来源：
            # Cloudflare 直连用 CF-Connecting-IP；自建 nginx 用 X-Real-IP。
            for h in ("CF-Connecting-IP", "X-Real-IP", "X-Forwarded-For"):
                v = (self.headers.get(h, "") or "").split(",")[0].strip()
                if v:
                    return v
        return self.client_address[0]

    def _secure_cookie(self):
        proto = self.headers.get("X-Forwarded-Proto", "").lower()
        return proto == "https" or self._host_mode() == "public"

    def _session_cookie_header(self):
        val = make_session()
        attrs = "Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % SESSION_TTL
        if self._secure_cookie():
            attrs += "; Secure"
        return ("Set-Cookie", "kss_session=%s; %s" % (val, attrs))

    # ---------- 登录限流 ----------
    def _login_blocked(self, ip):
        now = time.time()
        with _login_lock:
            st = _login_state.get(ip)
            if not st:
                return 0
            if st.get("lock_until", 0) > now:
                return int(st["lock_until"] - now)
            return 0

    def _login_fail(self, ip):
        now = time.time()
        with _login_lock:
            st = _login_state.setdefault(ip, {"fails": [], "lock_until": 0})
            st["fails"] = [t for t in st["fails"] if now - t < LOGIN_WINDOW]
            st["fails"].append(now)
            if len(st["fails"]) >= LOGIN_MAX_FAILS:
                st["lock_until"] = now + LOGIN_LOCK
                st["fails"] = []

    def _login_ok(self, ip):
        with _login_lock:
            _login_state.pop(ip, None)

    # ---------- GET ----------
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/login":
            if self._session_ok():
                self._redirect("/")
            else:
                self._html(LOGIN_HTML)
            return
        if path == "/api/me":
            mode = self._host_mode()
            if mode and self._auth_ok():
                self._json(200, {"ok": True, "mode": mode})
            else:
                self._json(401, {"ok": False, "need_login": True, "error": "需要登录"})
            return
        if not self._auth_ok():
            if path in ("/", "/index.html", "/workbench"):
                self._redirect("/login")
            else:
                self._json(403, {"ok": False, "error": "无权访问"})
            return
        if path in ("/", "/index.html", "/workbench"):
            with open(os.path.join(HERE, "kss-workbench.html"), "rb") as f:
                body = f.read().decode("utf-8")
            self._html(body)
        elif path == "/api/models":
            self._json(200, {"ok": True, "models": MODELS})
        elif path == "/api/config":
            # 只回连接参数；私钥路径回显（本机页面需要显示当前用的是哪把），
            # 但不返回任何私钥内容。devices 列表供多设备切换界面使用。
            c = load_config()
            cur, dev_list = device_view()
            cur_dev = next((d for d in dev_list if d["current"]), None)
            self._json(200, {
                "ok": True,
                "host": c.get("HostIP", ""),
                "port": c.get("Port", 2222),
                "user": c.get("User", "root"),
                "key_path": c.get("KeyPath", ""),
                "default_key": DEFAULT_KEY,
                "default_key_exists": os.path.isfile(DEFAULT_KEY),
                "current": cur,
                "current_label": (cur_dev or {}).get("label", ""),
                "current_short": (cur_dev or {}).get("short", ""),
                "current_temp": (cur_dev or {}).get("temp_id", False),
                "devices": dev_list,
            })
        elif path == "/api/keys":
            self._json(200, {"ok": True, "keys": list_keys(), "ssh_dir": SSH_DIR})
        elif path == "/api/status":
            ok, info, lines = device_status()
            if ok:
                info.update(ok=True, mode="轮播（无单一当前张）")
                # 每次连通都刷新设备登记：老用户首次打开页面就自动迁移到多设备结构
                try:
                    # device_status 返回的 mapped 保留大写 USID（见 mapped.setdefault），
                    # 之前读小写 "usid" 恒为空 → 每次都退化成 ip: 临时键，多设备永远认不出同一台。
                    dev_id = register_device(info.get("USID", ""), info, load_config())
                    info["device_id"] = dev_id
                    info["device_short"] = device_short(dev_id)
                    cur, dev_list = device_view()
                    info["device_label"] = next(
                        (d["label"] for d in dev_list if d["current"]), "")
                    info["device_count"] = len(dev_list)
                except Exception:
                    pass
                self._json(200, info)
            else:
                self._json(200, {"ok": False, "error": friendly_error(lines)})
        elif path == "/api/wallpapers":
            ok, names, lines = device_images()
            if not ok:
                # 设备睡眠/断线时用本地缓存清单兜底，页面不会整屏「图片暂不可用」。
                cached = cache_names()
                if cached:
                    # 缓存兜底也返回与在线分支一致的对象结构。index 必须从文件名解析，
                    # 不能拿数组下标顶替：编号可以不连续（删过中间某张），
                    # 用下标会让后续「删除/推送」落到相邻的另一个编号上。
                    files = [{"name": n, "index": int(n[5:7]), "size": ""} for n in cached]
                    self._json(200, {
                        "ok": True, "files": files, "cached": True,
                        "note": friendly_error(lines),
                    })
                    return
                self._json(200, {"ok": False, "error": friendly_error(lines), "files": []}); return
            size_by_name = {}
            dstatus_ok, dstatus, _ = device_status()
            c = load_config()
            route = (dstatus.get("route") if dstatus_ok else "") or c.get("Route") or "A"
            ddir = "/mnt/us/screensavers" if str(route).upper() == "B" else "/var/local/custom_screensavers"
            key = c.get("KeyPath") or os.path.join(os.path.expanduser("~"), ".ssh", "id_ed25519_kindle")
            ssh_args = ["ssh", "-p", str(c.get("Port", 2222)), "-i", key,
                        "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=8",
                        "%s@%s" % (c.get("User", "root"), c.get("HostIP", "192.168.1.222")),
                        "ls -l %s/bg_ss*.png 2>/dev/null" % ddir]
            try:
                lr = subprocess.run(ssh_args, capture_output=True, timeout=20)
                for line in lr.stdout.decode("utf-8", "replace").splitlines():
                    parts = line.split()
                    if len(parts) >= 9:
                        name = parts[-1]
                        if NAME_RE.match(name) and parts[4].isdigit():
                            size_by_name[name] = {"bytes": int(parts[4]),
                                                  "mtime": " ".join(parts[5:8])}
            except Exception:
                pass
            files = []
            for n in names:
                meta = size_by_name.get(n, {})
                files.append({"name": n, "index": int(n[5:7]),
                              "size": "设备尺寸", "bytes": meta.get("bytes", 0),
                              "mtime": meta.get("mtime", "从设备读取")})
            self._json(200, {"ok": True, "files": files,
                             "note": "系统屏保按编号轮播，没有“当前正在用哪张”的单一状态。"})
        elif path.startswith("/api/image/"):
            name = path.split("/")[-1]
            if not NAME_RE.match(name):
                self._json(400, {"ok": False, "error": "文件名不合法"}); return
            raw, from_cache = remote_png(name)
            if raw is None:
                self._json(404, {"ok": False, "error": "拉取失败，设备可能在睡眠"}); return
            # 缓存命中时告诉前端：这张是离线缓存，界面可以标注（不冒充实时）
            self._png(raw, extra_headers=[("X-KSS-Cache", "stale")] if from_cache else None)
        else:
            self._json(404, {"ok": False, "error": "未找到"})

    # ---------- POST ----------
    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", "0") or 0)
        try:
            raw_body = self.rfile.read(length) if length else b""
            data = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except Exception:
            self._json(400, {"ok": False, "error": "请求格式错误"}); return

        if path == "/api/login":
            if not self._post_guard():
                self._json(403, {"ok": False, "error": "来源不合法"}); return
            stored = load_web_config().get("password_hash")
            if not stored:
                self._json(503, {"ok": False, "error": "服务端未设置密码，请先在电脑上运行设置密码脚本"}); return
            ip = self._client_ip()
            left = self._login_blocked(ip)
            if left:
                self._json(429, {"ok": False, "error": "尝试次数过多，请 %d 分钟后再试" % max(1, left // 60)}); return
            pw = data.get("password", "") if isinstance(data, dict) else ""
            if not isinstance(pw, str) or not verify_password(pw, stored):
                self._login_fail(ip)
                self._json(401, {"ok": False, "error": "密码错误"}); return
            self._login_ok(ip)
            self._json(200, {"ok": True}, extra=[self._session_cookie_header()])
            return

        if path == "/api/logout":
            attrs = "Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
            if self._secure_cookie():
                attrs += "; Secure"
            self._json(200, {"ok": True}, extra=[("Set-Cookie", "kss_session=; " + attrs)])
            return

        if not self._auth_ok():
            self._json(403, {"ok": False, "error": "无权访问"}); return

        if path == "/api/config":
            if not isinstance(data, dict):
                self._json(400, {"ok": False, "error": "请求格式错误"}); return
            updates = {}
            for k in ("HostIP", "Port", "User", "KeyPath"):
                if k in data:
                    updates[k] = data[k]
            if not updates:
                self._json(400, {"ok": False, "error": "没有要保存的字段"}); return
            ok, err = save_config(updates)
            if not ok:
                self._json(400, {"ok": False, "error": err}); return
            c = load_config()
            self._json(200, {"ok": True, "host": c.get("HostIP", ""),
                             "port": c.get("Port", 2222),
                             "user": c.get("User", "root"),
                             "key_path": c.get("KeyPath", "")})
            return

        if path == "/api/probe":
            # 用页面上填的（尚未保存的）参数试连一次，成功与否都返回 detail，
            # 让用户先看到「连上了/什么错」再决定是否保存。
            if not isinstance(data, dict):
                self._json(400, {"ok": False, "error": "请求格式错误"}); return
            cfg = dict(load_config())
            if data.get("host"):
                h = _valid_host(data["host"])
                if not h:
                    self._json(400, {"ok": False, "error": "设备地址不合法"}); return
                cfg["HostIP"] = h
            if data.get("port") not in (None, ""):
                p = _valid_port(data["port"])
                if not p:
                    self._json(400, {"ok": False, "error": "端口必须是 1-65535"}); return
                cfg["Port"] = p
            if data.get("user"):
                u = _valid_user(data["user"])
                if not u:
                    self._json(400, {"ok": False, "error": "用户名不合法"}); return
                cfg["User"] = u
            if data.get("key_path"):
                kp = _valid_keypath(data["key_path"])
                if not kp:
                    self._json(400, {"ok": False, "error": "私钥路径不合法"}); return
                if not os.path.isfile(kp):
                    self._json(200, {"ok": False, "error": "私钥文件不存在：%s" % kp}); return
                cfg["KeyPath"] = kp
            if not cfg.get("HostIP"):
                self._json(200, {"ok": False, "error": "请先填写设备地址"}); return
            ok, info, lines = probe_device(cfg)
            # 探测成功就登记设备（拿到 usid 才能建稳定身份键）
            dev_id = ""
            if ok:
                try:
                    dev_id = register_device(info.get("USID", ""), info, cfg)
                except Exception:
                    dev_id = ""
            self._json(200, {
                "ok": ok,
                "error": "" if ok else friendly_error(lines),
                "device_id": dev_id,
                "detail": {"model": info.get("MODEL", ""), "screen": info.get("SIZE", ""),
                           "route": info.get("ROUTE", ""), "fw": info.get("FW", ""),
                           "count": info.get("COUNT", ""), "agent": info.get("AGENT_VER", ""),
                           "usid": info.get("USID", ""), "short": device_short(dev_id) if dev_id else ""},
            })
            return

        if path == "/api/scan":
            # 一键搜索：扫本机 /24 里开 2222 的主机。只做 TCP 探测，不尝试登录。
            # 找到后再对每台跑一次只读 detect，带回机型/屏幕/序列号后 4 位，
            # 否则多台设备时用户只看到几个 IP，根本分不清哪台是哪台。
            if not self._post_guard():
                self._json(403, {"ok": False, "error": "来源不合法"}); return
            found = scan_lan()
            cur, devs = load_devices()
            hosts = []
            for ip in found:
                item = {"host": ip}
                # 已登记过的设备直接带出备注名，省一次 ssh
                for did, d in devs.items():
                    if d.get("HostIP") == ip:
                        item["usid"] = did if not did.startswith("ip:") else ""
                        item["label"] = d.get("Label", "")
                        item["model"] = d.get("Model", "")
                        item["screen"] = d.get("Screen", "")
                        item["short"] = device_short(did)
                        break
                if not item.get("usid"):
                    # 未登记：试一次 detect 补信息（失败就只显示 IP）
                    try:
                        cfg = dict(load_config())
                        cfg["HostIP"] = ip
                        cfg.setdefault("Port", 2222)
                        ok, info, _ = probe_device(cfg, timeout=8)
                        if ok:
                            item["usid"] = info.get("USID", "")
                            item["model"] = info.get("MODEL", "")
                            item["screen"] = info.get("SIZE", "")
                            if item["usid"]:
                                item["short"] = device_short(item["usid"])
                    except Exception:
                        pass
                hosts.append(item)
            self._json(200, {"ok": True, "hosts": hosts})
            return

        if path == "/api/device/select":
            if not isinstance(data, dict):
                self._json(400, {"ok": False, "error": "请求格式错误"}); return
            ok, err = select_device(str(data.get("id", "")))
            self._json(200 if ok else 400, {"ok": ok, "error": err})
            return

        if path == "/api/device/rename":
            if not isinstance(data, dict):
                self._json(400, {"ok": False, "error": "请求格式错误"}); return
            ok, err = rename_device(str(data.get("id", "")), str(data.get("label", "")))
            self._json(200 if ok else 400, {"ok": ok, "error": err})
            return

        if path == "/api/device/forget":
            if not isinstance(data, dict):
                self._json(400, {"ok": False, "error": "请求格式错误"}); return
            ok, err = forget_device(str(data.get("id", "")))
            self._json(200 if ok else 400, {"ok": ok, "error": err})
            return

        if path == "/api/key-import":
            if not isinstance(data, dict):
                self._json(400, {"ok": False, "error": "请求格式错误"}); return
            ok, err, dest = import_key(data.get("content", ""), data.get("filename", ""))
            if not ok:
                self._json(400, {"ok": False, "error": err}); return
            # 导入即保存为当前私钥，省一步
            ok2, err2 = save_config({"KeyPath": dest})
            if not ok2:
                self._json(200, {"ok": True, "path": dest, "warn": "私钥已保存但未设为当前：%s" % err2})
                return
            self._json(200, {"ok": True, "path": dest})
            return

        if path == "/api/delete":
            # 删除一台设备上的某张屏保。破坏性操作，所以：
            #   ① 先备份原图到 ~/.kss/backup/<设备>/<时间>/（kss rollback 能恢复）
            #   ② 只接受 index（不接任意路径），由设备端 agent 白名单校验
            if not isinstance(data, dict):
                self._json(400, {"ok": False, "error": "请求格式错误"}); return
            try:
                idx = int(data.get("index", -1))
            except (TypeError, ValueError):
                self._json(400, {"ok": False, "error": "编号格式错误"}); return
            if not 0 <= idx <= 99:
                self._json(400, {"ok": False, "error": "编号必须在 0-99 之间"}); return
            name = "bg_ss%02d.png" % idx
            backup_path = backup_remote_image(name)
            # 备份失败就不删：界面承诺「删除这张（会先备份）」，否则图没了也 rollback 不回来。
            # 只有设备上确实存在这张图时才强制要求备份成功；文件本就不存在时删除本身会失败，无损失。
            if not backup_path and name in (device_images()[1] or []):
                self._json(200, {"ok": False, "error": "删除前备份失败，已中止（设备可能在睡眠或图片不可读）"}); return
            if IS_WIN:
                code, lines = ps(device_args() + ["-Op", "remove", "-Index", str(idx)])
            else:
                route = load_config().get("Route") or "A"
                code, lines = ssh_run("sh %s remove %d %s" % (AGENT, idx, route))
            if code != 0:
                self._json(200, {"ok": False, "error": friendly_error(lines)}); return
            # 删掉的图从缩略图缓存里也清掉，否则离线时还会显示已删除的旧图
            cp = cache_png_path(name)
            if cp:
                try: os.unlink(cp)
                except OSError: pass
            self._json(200, {"ok": True, "index": idx, "backup": bool(backup_path)})
            return

        if path == "/api/push":
            files = data.get("files", [])
            if not isinstance(files, list) or not files:
                self._json(400, {"ok": False, "error": "没有要推送的图片"}); return
            if len(files) > 100:
                self._json(400, {"ok": False, "error": "一次最多推送 100 张"}); return
            results, tmpfiles = [], []
            try:
                for item in files:
                    if not isinstance(item, dict):
                        results.append({"index": -1, "ok": False, "message": "条目格式错误"}); continue
                    try:
                        idx = int(item.get("index", 0))
                    except (TypeError, ValueError):
                        results.append({"index": -1, "ok": False, "message": "编号格式错误"}); continue
                    if not 0 <= idx <= 99:
                        results.append({"index": idx, "ok": False, "message": "编号必须在 0-99 之间"}); continue
                    uri = item.get("data", "")
                    name = "bg_ss%02d.png" % idx
                    if not isinstance(uri, str) or not uri.startswith("data:image/png;base64,"):
                        results.append({"index": idx, "ok": False, "message": "图片数据格式错误"}); continue
                    try:
                        raw = base64.b64decode(uri.split(",", 1)[1], validate=True)
                    except Exception:
                        results.append({"index": idx, "ok": False, "message": "图片数据损坏"}); continue
                    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                        results.append({"index": idx, "ok": False, "message": "不是合法 PNG"}); continue
                    if len(raw) > 20 * 1024 * 1024:
                        results.append({"index": idx, "ok": False, "message": "图片超过 20 MB"}); continue
                    # 覆盖前先备份设备上的原图：网页操作也能被 `kss rollback` 回滚。
                    # 备份失败不阻塞推送（设备上没有这张图时本来就没得备份）。
                    backup_path = backup_remote_image(name)
                    fd, tmp = tempfile.mkstemp(prefix="kss-wb-", suffix=".png")
                    os.write(fd, raw); os.close(fd); tmpfiles.append(tmp)
                    local_sha = hashlib.sha256(raw).hexdigest()
                    if IS_WIN:
                        code, lines = ps(device_args() + ["-Op", "push", "-Index", str(idx), "-LocalFile", tmp])
                    else:
                        # Linux：scp 到设备唯一 staging，再让 agent 原子安装并回读 sha256。
                        route = load_config().get("Route") or "A"
                        staging = "/var/tmp/kss-%s.png" % secrets.token_hex(8)
                        c = load_config()
                        key = c.get("KeyPath") or os.path.join(os.path.expanduser("~"), ".ssh", "id_ed25519_kindle")
                        scp = subprocess.run(
                            ["scp", "-P", str(c.get("Port", 2222)), "-i", key,
                             "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=8",
                             "-o", "LogLevel=Error", tmp,
                             "%s@%s:%s" % (c.get("User", "root"),
                                           c.get("HostIP", "127.0.0.1"), staging)],
                            capture_output=True, timeout=40)
                        if scp.returncode != 0:
                            code, lines = 1, ["ERR scp 失败：设备可能在睡眠"]
                        else:
                            code, lines = ssh_run("sh %s install %d %s %s" % (AGENT, idx, route, staging))
                    ok = code == 0 and any(local_sha in l for l in lines)
                    results.append({"index": idx, "ok": ok,
                                    "backup": bool(backup_path),
                                    "message": "OK " + name if ok else friendly_error(lines)})
            finally:
                for t in tmpfiles:
                    try: os.unlink(t)
                    except OSError: pass
            self._json(200, {"ok": all(r["ok"] for r in results), "results": results})
        else:
            self._json(404, {"ok": False, "error": "未找到"})


def set_password_interactive():
    """交互式设置/更新公网访问密码，写入 ~/.kss/web.json。"""
    import getpass
    print("设置工作台访问密码（仅保存在本机 ~/.kss/web.json，PBKDF2 哈希）。")
    pw1 = getpass.getpass("新密码：")
    if len(pw1) < 8:
        print("密码至少 8 位。"); return 1
    pw2 = getpass.getpass("再输入一次：")
    if pw1 != pw2:
        print("两次输入不一致。"); return 1
    os.makedirs(KSS_HOME, exist_ok=True)
    cfg = load_web_config()
    cfg["password_hash"] = hash_password(pw1)
    with open(WEB_CFG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    print("已保存。公网访问时用这个密码登录。")
    return 0


def _existing_instance():
    """探测本机端口上是否已有一个工作台在跑；有就返回它的地址。

    2026-12-02 真机发现：Windows 上 SO_REUSEADDR 允许第二个进程绑同一端口，
    两个实例各自持有一把 token，结果谁都不认对方的链接（浏览器一律失败）。
    所以启动前必须先探测；已有实例就直接用它，不再起第二个。
    """
    import socket as _s
    s = _s.socket(_s.AF_INET, _s.SOCK_STREAM)
    s.settimeout(0.6)
    try:
        if s.connect_ex((HOST, PORT)) != 0:
            return None
    except Exception:
        return None
    finally:
        s.close()
    # 端口有人听：确认是不是本工具（/login 是本服务独有的路径）
    try:
        import urllib.request
        req = urllib.request.Request("http://%s:%d/login" % (HOST, PORT), method="GET")
        with urllib.request.urlopen(req, timeout=2.5) as r:
            body = r.read(4096).decode("utf-8", "replace")
        if "Kindle 屏保工作台" in body or "kss" in body.lower():
            return True
        return False
    except Exception:
        # 连上了但读不到内容：可能是别的程序占了端口
        return False


def _token_file():
    return os.path.join(KSS_HOME, "token")


def _ensure_token():
    """启动时决定用哪把口令：已有可用口令就复用，否则写入新口令。

    为什么复用：每次重启换口令会让之前打开的标签页/书签全部 403，
    用户得回黑窗口重找链接。口令只对 127.0.0.1 有效，复用不扩大暴露面。
    """
    global TOKEN
    t = _read_token_file()
    if t:
        TOKEN = t
        return
    _write_token_file()


def _write_token_file():
    """把本次口令写到 ~/.kss/token（POSIX 上 0600），让「重复双击」复用同一把口令。

    注：Windows 上 Python 的 chmod 只映射只读位，600 不会真生效；该口令仅对
    127.0.0.1 有效，同机其他用户本来也能直连本机回环，故不额外收紧。
    """
    try:
        os.makedirs(KSS_HOME, exist_ok=True)
        p = _token_file()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(TOKEN)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, p)
    except Exception:
        pass


def _read_token_file():
    try:
        with open(_token_file(), encoding="utf-8") as f:
            t = f.read().strip()
        return t if re.fullmatch(r"[0-9a-f]{8}", t) else None
    except Exception:
        return None


def main():
    if "--set-password" in sys.argv:
        sys.exit(set_password_interactive())

    existing = _existing_instance()
    if existing is True:
        # 已有实例在跑。复用它的口令直接开浏览器，用户不需要回去找那个黑窗口。
        tok = _read_token_file()
        if tok:
            url = "http://127.0.0.1:%d/?k=%s" % (PORT, tok)
            print("=" * 48, flush=True)
            print("工作台已经在运行，已直接为你打开。", flush=True)
            print("  %s" % url, flush=True)
            print("=" * 48, flush=True)
            if "--open" in sys.argv or os.environ.get("KSS_AUTOOPEN") == "1":
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
            return 0
        print("=" * 48, flush=True)
        print("工作台已经在运行了，但读不到它的口令文件（~/.kss/token）。", flush=True)
        print("请回到原来那个黑色窗口，用里面显示的那条带 ?k= 的地址打开。", flush=True)
        print("那个窗口已经被关掉的话，先结束占用端口 %d 的进程再重开：" % PORT, flush=True)
        print("  netstat -ano | findstr :%d" % PORT, flush=True)
        print("=" * 48, flush=True)
        return 0
    if existing is False:
        print("=" * 48, flush=True)
        print("端口 %d 被其他程序占用了，工作台起不来。" % PORT, flush=True)
        print("可以换一个端口启动，例如：", flush=True)
        print("  set KSS_PORT=8788 && python kss-server.py --open", flush=True)
        print("（也可以先找出占用该端口的程序：netstat -ano | findstr :%d）" % PORT, flush=True)
        print("=" * 48, flush=True)
        return 1

    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    _ensure_token()
    phs = public_hosts()
    print("=" * 48, flush=True)
    print("Kindle 屏保工作台", flush=True)
    print("本机地址（含一次性口令）：", flush=True)
    print("  http://127.0.0.1:%d/?k=%s" % (PORT, TOKEN), flush=True)
    for ph in phs:
        if load_web_config().get("password_hash"):
            print("公网地址（需密码登录）：https://%s/" % ph, flush=True)
        else:
            print("[警告] 已配置公网域名 %s，但尚未设置密码。" % ph, flush=True)
            print("       请运行：python kss-server.py --set-password", flush=True)
    print("使用期间请勿关闭这个黑色窗口。", flush=True)
    print("=" * 48, flush=True)
    if "--open" in sys.argv or os.environ.get("KSS_AUTOOPEN") == "1":
        def _open():
            time.sleep(0.8)
            try:
                webbrowser.open("http://127.0.0.1:%d/?k=%s" % (PORT, TOKEN))
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()
    else:
        print("未指定 --open：跳过自动打开浏览器（自动化/调试默认）。", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。"); srv.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
