# -*- coding: utf-8 -*-
"""
MC 原版一键开服器 v1.0 (Radmin VPN 适配版)
纯 Python 标准库实现，零第三方运行依赖，方便 PyInstaller 打包为独立单文件 EXE。
特性：
- 优先使用国内 BMCLAPI 镜像拉取 Mojang 原版版本清单与 server.jar，失败自动回退官方源
- 自动读取版本 JSON 中的 javaVersion.majorVersion，精准匹配 Java 8 / 17 / 21 / 25 等
- 优先复用本机已有 Java；缺失时自动从清华镜像 / Adoptium 官方源下载便携版 JRE
- 支持手动指定本地 java.exe 与 server.jar 兜底
- 自动检测 Radmin VPN (26.x.x.x) 虚拟网卡 IP 并一键复制联机地址
- 一键触发 Windows 原生 UAC 授权放行防火墙端口
- 内置实时控制台、安全关服(stop)、设为OP、一键备份存档、常见报错中文翻译
"""

from __future__ import annotations

import concurrent.futures
import ctypes
import hashlib
import json
import os
import platform
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import tempfile
import uuid
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from pathlib import Path
try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:
    tk = filedialog = messagebox = ttk = None

APP_TITLE = "MC 原版一键开服器 v2.0"

# 现代深空暗黑配色体系
THEME = {
    "bg": "#0B1120",          # 全局深海黑背景
    "surface": "#131C31",     # 卡片底色
    "surface_alt": "#0F172A", # 内嵌面板底色
    "surface_hi": "#1E293B",  # 次级按钮 / 悬浮底色
    "border": "#24324D",      # 精致卡片细边框
    "border_hi": "#334155",   # 高亮边框
    "text": "#F1F5F9",        # 主文字
    "text_dim": "#94A3B8",    # 次要文字
    "text_muted": "#64748B",  # 提示文字
    "accent": "#10B981",      # 翡翠绿主强调
    "accent_hov": "#059669",
    "blue": "#38BDF8",        # 科技蓝
    "blue_bg": "#172554",
    "blue_btn": "#2563EB",
    "blue_hov": "#1D4ED8",
    "danger": "#EF4444",      # 珊瑚红
    "danger_hov": "#DC2626",
    "danger_soft": "#3B1822",
    "danger_txt": "#FCA5A5",
    "amber": "#F59E0B",       # 琥珀金
    "amber_soft": "#332611",
    "amber_txt": "#FCD34D",
    "console_bg": "#080D1A",  # 控制台纯深底
}
USER_AGENT = "MCQuickServer/1.0 (Windows)"
BMCLAPI_BASE = "https://bmclapi2.bangbang93.com"
MOJANG_MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
BMCLAPI_MANIFEST = f"{BMCLAPI_BASE}/mc/game/version_manifest_v2.json"
RADMIN_URL = "https://www.radmin-vpn.com/cn/"

# MC 原版常用指令与智能子参数补全表
MC_COMMANDS = [
    "ban", "ban-ip", "banlist", "clear", "deop", "difficulty", "effect",
    "enchant", "experience", "fill", "gamemode", "gamerule", "give", "help",
    "kick", "kill", "list", "locate", "msg", "op", "pardon", "pardon-ip",
    "save-all", "save-off", "save-on", "say", "seed", "setblock",
    "setworldspawn", "spawnpoint", "stop", "summon", "teleport", "tell",
    "time", "title", "tp", "weather", "whisper", "whitelist", "xp",
]

MC_SUBCOMMANDS: dict[str, list[str]] = {
    "gamemode": ["survival", "creative", "adventure", "spectator"],
    "difficulty": ["peaceful", "easy", "normal", "hard"],
    "weather": ["clear", "rain", "thunder"],
    "time": ["set", "add", "query"],
    "whitelist": ["on", "off", "list", "add", "remove", "reload"],
    "gamerule": [
        "keepInventory", "doDaylightCycle", "doWeatherCycle",
        "mobGriefing", "doMobSpawning", "showDeathMessages",
        "doImmediateRespawn", "fallDamage", "fireDamage", "drowningDamage",
        "doInsomnia", "playersSleepingPercentage",
        "keep_inventory", "mob_griefing", "advance_time", "advance_weather",
        "spawn_phantoms", "immediate_respawn", "players_sleeping_percentage",
        "pvp", "fall_damage", "fire_damage", "drowning_damage", "spawn_mobs",
    ],
}

MC_SECOND_ARG: dict[tuple[str, str], list[str]] = {
    ("time", "set"): ["day", "noon", "night", "midnight"],
    ("time", "query"): ["daytime", "gametime", "day"],
}

MC_PLAYER_ARG_CMDS = {
    "op", "deop", "kick", "ban", "tp", "teleport", "give", "effect",
    "clear", "kill", "tell", "msg", "whisper", "xp", "experience",
    "gamemode", "spawnpoint", "title", "enchant",
}

# 指令与常见参数的简明中文说明
MC_CMD_DESC: dict[str, str] = {
    "ban": "封禁玩家（/ban 玩家名）",
    "ban-ip": "封禁 IP 地址",
    "banlist": "查看封禁列表",
    "clear": "清空玩家背包物品（/clear 玩家名）",
    "deop": "取消管理员权限（/deop 玩家名）",
    "difficulty": "设置游戏难度（peaceful/easy/normal/hard）",
    "effect": "给玩家加/清药水效果",
    "enchant": "给手持物品附魔",
    "experience": "增加/设置经验值",
    "fill": "批量填充方块区域",
    "gamemode": "切换游戏模式（如 /gamemode creative 玩家）",
    "gamerule": "修改世界规则（如 /gamerule keepInventory true）",
    "give": "给玩家发物品（如 /give 玩家 diamond 64）",
    "help": "查看所有可用指令列表",
    "kick": "踢出玩家（/kick 玩家名）",
    "kill": "击杀指定玩家或实体",
    "list": "查看当前在线玩家",
    "locate": "查找附近结构/群系坐标",
    "msg": "给指定玩家发私聊消息",
    "op": "授予管理员权限（/op 玩家名）",
    "pardon": "解除玩家封禁",
    "pardon-ip": "解除 IP 封禁",
    "save-all": "立即保存世界存档",
    "save-off": "暂停自动保存",
    "save-on": "恢复自动保存",
    "say": "以服务器身份全服公告发言",
    "seed": "查看当前世界种子",
    "setblock": "修改指定坐标的方块",
    "setworldspawn": "设置世界出生点",
    "spawnpoint": "设置玩家重生点",
    "stop": "安全保存并关闭服务器",
    "summon": "生成实体/生物",
    "teleport": "传送玩家到人或坐标",
    "tell": "给指定玩家发私聊消息",
    "time": "设置或查看时间（如 /time set day）",
    "title": "在玩家屏幕中央显示大标题",
    "tp": "传送玩家（如 /tp 玩家A 玩家B）",
    "weather": "切换天气（clear晴 / rain雨 / thunder雷）",
    "whisper": "给指定玩家发私聊消息",
    "whitelist": "管理白名单（on开 / off关 / add加人）",
    "xp": "增加/设置经验值",
    # 常用参数说明
    "survival": "生存模式",
    "creative": "创造模式",
    "adventure": "冒险模式",
    "spectator": "旁观模式",
    "peaceful": "和平难度",
    "easy": "简单难度",
    "normal": "普通难度",
    "hard": "困难难度",
    "clear_weather": "晴天",
    "rain": "下雨",
    "thunder": "雷暴",
    "day": "白天",
    "noon": "正午",
    "night": "夜晚",
    "midnight": "午夜",
    "set": "设为指定值",
    "add": "增加指定数值",
    "query": "查询当前值",
    "on": "开启",
    "off": "关闭",
    "remove": "移除",
    "reload": "重新加载",
    "true": "开启",
    "false": "关闭",
    "keepInventory": "死亡不掉落（后面填 true/false）",
    "doDaylightCycle": "昼夜更替（true/false）",
    "doWeatherCycle": "天气变化（true/false）",
    "mobGriefing": "生物破坏方块（true/false）",
    "doMobSpawning": "自然刷怪（true/false）",
    "showDeathMessages": "显示死亡信息（true/false）",
    "doImmediateRespawn": "立即重生（true/false）",
    "fallDamage": "摔落伤害（true/false）",
    "fireDamage": "火焰伤害（true/false）",
    "drowningDamage": "溺水伤害（true/false）",
    "doInsomnia": "生成幻翼（true/false）",
    "playersSleepingPercentage": "跳过夜晚所需睡觉玩家比例",
    "keep_inventory": "死亡不掉落（1.21.11+/26.x，true/false）",
    "mob_griefing": "生物破坏方块（1.21.11+/26.x，true/false）",
    "advance_time": "昼夜更替（1.21.11+/26.x，true/false）",
    "advance_weather": "天气变化（1.21.11+/26.x，true/false）",
    "spawn_phantoms": "生成幻翼（1.21.11+/26.x，true/false）",
    "immediate_respawn": "立即重生（1.21.11+/26.x，true/false）",
    "players_sleeping_percentage": "睡觉跳过夜晚比例（1.21.11+/26.x）",
    "pvp": "玩家互相伤害（true/false）",
    "fall_damage": "摔落伤害（1.21.11+/26.x，true/false）",
    "fire_damage": "火焰伤害（1.21.11+/26.x，true/false）",
    "drowning_damage": "溺水伤害（1.21.11+/26.x，true/false）",
    "spawn_mobs": "自然刷怪（1.21.11+/26.x，true/false）",
    "@p": "最近的玩家",
    "@a": "所有玩家",
    "@r": "随机一名玩家",
    "@s": "执行者自己",
    "@e": "所有实体",
}


def app_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def user_config_path() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "MCQuickServer" / "config.json"
    return Path.home() / ".mc_quick_server" / "config.json"


def load_user_config() -> dict:
    p = user_config_path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_config_lock = threading.Lock()


def atomic_text(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(content, encoding="utf-8")
        for attempt in range(5):
            try:
                temp.replace(path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.03)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def save_user_config(cfg: dict) -> None:
    with _config_lock:
        atomic_text(user_config_path(), json.dumps(cfg, ensure_ascii=False, indent=2))


class DiskSpaceError(OSError):
    pass


def check_space(folder, needed):
    p = Path(folder)
    while not p.exists() and p != p.parent:
        p = p.parent
    free = shutil.disk_usage(p).free
    if free < needed + 64 * 1024**2:
        raise DiskSpaceError(f"磁盘空间不足，请至少留出 {needed / 1024**2 + 64:.0f} MB")


def default_recommended_data_dir() -> Path:
    """推荐一个干净的数据总目录（绝不默认放桌面）"""
    if Path("D:\\").exists():
        return Path(r"D:\MC一键开服器")
    return Path.home() / "Documents" / "MC一键开服器"


def normalize_data_and_server_root(picked: Path) -> tuple[Path, Path]:
    """避免用户选了 servers 文件夹后出现 servers\\servers 双层嵌套；若选中目录本身已是存档集合则直接复用"""
    if picked.name.lower() == "servers":
        return picked.parent, picked
    servers_sub = picked / "servers"
    if not servers_sub.exists() and picked.is_dir():
        try:
            for child in picked.iterdir():
                if child.is_dir() and ((child / "mc_instance.json").is_file() or (child / "server.jar").is_file()):
                    return picked, picked
        except OSError:
            pass
    return picked, servers_sub


def auto_scan_mc_assets(extra_dirs: list[Path]) -> tuple[list[Path], list[Path]]:
    """
    快速扫描电脑常见位置上的 MC 服务端存档目录与独立 server.jar 核心。
    返回 (server_roots, server_jars)，严格排除 .minecraft/versions 客户端 jar。
    """
    search_roots: list[Path] = []
    seen_roots: set[str] = set()

    def add_root(p: Path) -> None:
        if not p.exists() or not p.is_dir():
            return
        k = str(p.resolve()).lower()
        if k not in seen_roots:
            seen_roots.add(k)
            search_roots.append(p)

    for p in extra_dirs:
        add_root(p)
        add_root(p.parent)

    home = Path.home()
    for p in [home / "Desktop", home / "Downloads", home / "Documents", Path("D:\\")]:
        add_root(p)

    found_save_roots: list[Path] = []
    seen_save_roots: set[str] = set()
    found_jars: list[Path] = []
    seen_jars: set[str] = set()

    skip_names = {
        "windows", "program files", "program files (x86)", "programdata",
        "$recycle.bin", "system volume information", "node_modules", ".git",
        "__pycache__", "runtime", "backups", ".minecraft", "assets", "libraries",
    }

    for root in search_roots:
        root_depth = len(root.parts)
        try:
            for cur_root, dirnames, filenames in os.walk(root):
                cur_path = Path(cur_root)
                depth = len(cur_path.parts) - root_depth
                # 限制深度，避免全盘卡死
                if depth >= 3:
                    dirnames[:] = []
                else:
                    dirnames[:] = [
                        d for d in dirnames
                        if d.lower() not in skip_names and not d.startswith(".")
                    ]

                low_files = {f.lower() for f in filenames}
                has_meta = "mc_instance.json" in low_files
                has_world = "world" in {d.lower() for d in dirnames}
                has_props = "server.properties" in low_files
                has_srv_jar = "server.jar" in low_files

                # 识别服务端存档目录（避免把桌面、下载、文档、盘符根目录直接当作总数据目录）
                if has_meta or (has_srv_jar and (has_world or has_props)):
                    parent = cur_path.parent
                    protected = {
                        str(p.resolve()).lower()
                        for p in (home, home / "Desktop", home / "Downloads", home / "Documents")
                        if p.exists()
                    }
                    try:
                        parent_key = str(parent.resolve()).lower()
                        is_drive_root = parent.resolve() == parent.resolve().parent
                    except OSError:
                        parent_key = ""
                        is_drive_root = True
                    if parent_key and not is_drive_root and parent_key not in protected and parent_key not in seen_save_roots:
                        seen_save_roots.add(parent_key)
                        found_save_roots.append(parent)

                if has_srv_jar:
                    jp = cur_path / "server.jar"
                    try:
                        jk = str(jp.resolve()).lower()
                    except OSError:
                        continue
                    if jk not in seen_jars and ".minecraft" not in jk:
                        seen_jars.add(jk)
                        found_jars.append(jp)
        except Exception:
            continue

    return found_save_roots, found_jars


def enable_high_dpi() -> None:
    try:
        # Windows 10/11 Per-Monitor V2，适配 1080P / 2K / 4K 多屏缩放
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def get_dpi_scale(root: tk.Tk) -> float:
    """获取当前屏幕实际 DPI 缩放倍数（96 DPI = 1.0）"""
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
        if dpi and dpi >= 72:
            return max(1.0, min(dpi / 96.0, 2.5))
    except Exception:
        pass
    try:
        dpi = float(root.winfo_fpixels("1i"))
        if dpi >= 72:
            return max(1.0, min(dpi / 96.0, 2.5))
    except Exception:
        pass
    return 1.0


def http_get_json(url: str, timeout: int = 12) -> dict | list:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return json.loads(raw.decode("utf-8"))


def http_get_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def mirror_mojang_url(url: str) -> list[str]:
    """返回 [国内 BMCLAPI 镜像, Mojang 官方源] 顺序列表"""
    urls: list[str] = []
    if "piston-meta.mojang.com" in url:
        urls.append(url.replace("https://piston-meta.mojang.com", BMCLAPI_BASE))
    elif "launchermeta.mojang.com" in url:
        urls.append(url.replace("https://launchermeta.mojang.com", BMCLAPI_BASE))
    elif "piston-data.mojang.com" in url:
        urls.append(url.replace("https://piston-data.mojang.com", BMCLAPI_BASE))
    elif "launcher.mojang.com" in url:
        urls.append(url.replace("https://launcher.mojang.com", BMCLAPI_BASE))
    if url not in urls:
        urls.append(url)
    return urls


def sha1_of_file(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _friendly_source_name(url: str) -> str:
    if "bmclapi2.bangbang93.com" in url:
        return "BMCLAPI 国内镜像"
    if "piston-data.mojang.com" in url or "piston-meta.mojang.com" in url or "launcher.mojang.com" in url:
        return "Mojang 官方源"
    if "mirrors.tuna.tsinghua.edu.cn" in url:
        return "清华 TUNA 镜像"
    if "adoptium.net" in url or "github.com" in url:
        return "Adoptium 官方源"
    return url.split("/")[2] if "://" in url else url


def _probe_url_speed(url: str, sample_bytes: int = 262144, timeout: float = 3.5) -> float:
    """并发测速单个下载链接（最多读取 256KB / 3.5s），返回估算字节/秒，失败返回 0"""
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT, "Range": f"bytes=0-{sample_bytes - 1}"},
        )
        t0 = time.time()
        got = 0
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            while got < sample_bytes:
                if time.time() - t0 > timeout:
                    break
                chunk = resp.read(32768)
                if not chunk:
                    break
                got += len(chunk)
        elapsed = max(time.time() - t0, 0.05)
        if got < 16384:
            return 0.0
        return got / elapsed
    except Exception:
        return 0.0


def rank_urls_by_speed(urls: list[str], log_cb) -> list[str]:
    """多源并发测速，按真实下载速度从快到慢排序"""
    if len(urls) <= 1:
        return urls
    log_cb(f"[测速] 正在对 {len(urls)} 个下载源并发测速择优...")
    results: list[tuple[float, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(urls))) as pool:
        future_map = {pool.submit(_probe_url_speed, u): u for u in urls}
        for fut in concurrent.futures.as_completed(future_map):
            u = future_map[fut]
            try:
                bps = fut.result()
            except Exception:
                bps = 0.0
            results.append((bps, u))
            name = _friendly_source_name(u)
            if bps > 0:
                log_cb(f"[测速] {name}：{bps / (1024 * 1024):.2f} MB/s")
            else:
                log_cb(f"[测速] {name}：超时或不可用")

    results.sort(key=lambda x: x[0], reverse=True)
    ordered = [u for _, u in results]
    best_bps, best_u = results[0]
    if best_bps > 0:
        log_cb(f"[择优] 自动选用最快源：{_friendly_source_name(best_u)}（{best_bps / (1024 * 1024):.2f} MB/s）")
    return ordered


def _probe_url_latency_ms(url: str, timeout: float = 3.0) -> float:
    """测量单个下载源的首包响应延迟（ms），失败返回 0。
    对 BMCLAPI 改用 requests 手动跟踪 302，避免 urllib 握手超时误判，最多重试 2 次控制限流消耗。
    """
    try:
        import requests
    except ImportError:
        requests = None

    if requests is None:
        try:
            t0 = time.perf_counter()
            req = urllib.request.Request(
                url,
                headers={"User-Agent": USER_AGENT, "Range": "bytes=0-1023"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp.read(1024)
                return max(1.0, (time.perf_counter() - t0) * 1000.0)
        except Exception:
            return 0.0

    is_bmcl = "bmclapi2.bangbang93.com" in url
    max_tries = 2 if is_bmcl else 1
    req_timeout = (min(2.5, timeout), min(2.5, timeout)) if is_bmcl else (timeout, timeout)
    failed_hosts: set[str] = set()
    with requests.Session() as sess:
        sess.headers.update({"User-Agent": USER_AGENT})
        for _ in range(max_tries):
            t0 = time.perf_counter()
            try:
                target = url
                if is_bmcl:
                    r0 = sess.get(url, allow_redirects=False, timeout=req_timeout)
                    try:
                        if r0.status_code == 429:
                            return 0.0
                        if r0.status_code in (301, 302, 303, 307, 308) and r0.headers.get("Location"):
                            target = urllib.parse.urljoin(url, r0.headers["Location"])
                        elif r0.status_code in (200, 206):
                            return max(1.0, (time.perf_counter() - t0) * 1000.0)
                        else:
                            continue
                    finally:
                        r0.close()
                    host = urllib.parse.urlparse(target).netloc.lower()
                    if host in failed_hosts:
                        continue
                r = sess.get(target, headers={"Range": "bytes=0-1023"}, stream=True, timeout=req_timeout)
                try:
                    if r.status_code in (200, 206):
                        for _chunk in r.iter_content(chunk_size=1024):
                            break
                        return max(1.0, (time.perf_counter() - t0) * 1000.0)
                    if is_bmcl:
                        failed_hosts.add(urllib.parse.urlparse(target).netloc.lower())
                finally:
                    r.close()
            except Exception:
                if is_bmcl and target != url:
                    failed_hosts.add(urllib.parse.urlparse(target).netloc.lower())
                time.sleep(0.1)
    return 0.0


def _resolve_range_target(url: str, timeout: int = 20, log_cb=None) -> tuple[str | None, int]:
    """探测下载源是否支持 HTTP Range 并锁定真实直链。
    返回 (final_url, total_bytes)：
    - final_url 为有效 URL 且 total_bytes > 0：可启用并发分段下载
    - final_url is None 且 total_bytes == 0：源正常响应但不支持 Range，回退单流下载
    - 探测失败（超时/SSL/限流等）：抛出 RuntimeError，让上层直接秒切备用源，避免单流再撞一次坏链
    """
    import requests

    is_bmcl = "bmclapi2.bangbang93.com" in url
    max_tries = 5 if is_bmcl else 1
    failed_hosts: set[str] = set()
    last_err: Exception | str | None = None
    attempts = 0

    with requests.Session() as sess:
        sess.headers.update({"User-Agent": USER_AGENT})
        for _ in range(max_tries):
            attempts += 1
            target = url
            try:
                if is_bmcl:
                    r0 = sess.get(url, allow_redirects=False, timeout=(2.5, 2.5))
                    try:
                        if r0.status_code == 429:
                            raise RuntimeError("BMCLAPI 触发短时限流 (HTTP 429)，已快速切换下一源")
                        if r0.status_code == 404:
                            raise RuntimeError("BMCLAPI 返回 404（文件未同步），已快速切换下一源")
                        if r0.status_code in (301, 302, 303, 307, 308) and r0.headers.get("Location"):
                            target = urllib.parse.urljoin(url, r0.headers["Location"])
                        elif r0.status_code == 200:
                            return (None, 0)
                        else:
                            last_err = f"HTTP {r0.status_code}"
                            time.sleep(0.1)
                            continue
                    finally:
                        r0.close()

                    host = urllib.parse.urlparse(target).netloc.lower()
                    if host in failed_hosts:
                        last_err = f"重复分配到不可用节点 {host}"
                        time.sleep(0.08)
                        continue

                p_timeout = (2.5, 4.0) if is_bmcl else (4.0, min(6.0, float(timeout)))
                r = sess.get(
                    target,
                    headers={"Range": "bytes=0-0"},
                    stream=True,
                    allow_redirects=True,
                    timeout=p_timeout,
                )
                try:
                    if r.status_code == 206:
                        if is_bmcl and "bmclapi2.bangbang93.com" in (r.url or "").lower():
                            last_err = "镜像重定向回主站，已跳过"
                            time.sleep(0.08)
                            continue
                        cr = r.headers.get("Content-Range", "")
                        m = re.search(r"/(\d+)\s*$", cr)
                        if not m:
                            return (None, 0)
                        final_url = r.url or target
                        total = int(m.group(1))
                        if is_bmcl and log_cb:
                            node_host = urllib.parse.urlparse(final_url).netloc
                            log_cb(f"[节点] 已锁定 BMCLAPI 可用节点：{node_host}")
                        return (final_url, total)
                    if r.status_code == 200:
                        return (None, 0)
                    last_err = f"HTTP {r.status_code}"
                    if is_bmcl:
                        failed_hosts.add(urllib.parse.urlparse(target).netloc.lower())
                finally:
                    r.close()
            except RuntimeError:
                raise
            except Exception as ex:
                last_err = ex
                if is_bmcl and target != url:
                    failed_hosts.add(urllib.parse.urlparse(target).netloc.lower())
                time.sleep(0.1)

    if is_bmcl:
        raise RuntimeError(f"BMCLAPI 节点探测失败（已快速尝试 {attempts} 次）：{last_err}")
    raise RuntimeError(f"下载源探测失败：{last_err}")


_range_limits = {}
_range_lock = threading.Lock()


def range_workers(url, total, limit):
    from urllib.parse import urlsplit
    with _range_lock:
        host = urlsplit(url).hostname
        return max(1, min(limit, _range_limits.get(host, 16), max(2, total // (2 * 1024**2))))


def _parallel_range_download(
    url: str,
    tmp_path: Path,
    progress_cb,
    log_cb,
    timeout: int = 20,
    stop_flag: threading.Event | None = None,
    workers: int = 32,
    chunk_size: int = 512 * 1024,
    slow_abort_mb: float = 0.0,
    slow_grace_sec: float = 5.0,
) -> bool:
    """支持 HTTP Range 的 32 线程并发分段下载（单连接被限速时可提速 10~20 倍）。
    先用 requests 解析一次 302 跳转并锁定可用节点直链，避免 32 个分段请求打爆 BMCLAPI 的短时限流（10次/窗口）。
    各工作线程复用连接池（keep-alive）减少 TLS 握手失败；若 slow_abort_mb > 0 且持续低速，自动中止供上层秒切备用源。
    返回 True 表示并发下载成功，False 表示源正常响应但不支持 Range 或文件小于 2MB（可回退单流下载）。
    探测阶段网络/SSL/限流失败则直接抛出 RuntimeError，让上层秒切备用源。
    """
    try:
        import requests
        from requests.adapters import HTTPAdapter
    except ImportError:
        return False

    final_url, total = _resolve_range_target(url, timeout=timeout, log_cb=log_cb)
    if not final_url or total <= 0:
        return False

    if total < 2 * 1024 * 1024:
        return False

    workers = range_workers(url, total, workers)
    log_cb(f"[加速] 已启用 {workers} 线程并发分段下载（共 {total / (1024 * 1024):.1f} MB）")
    ranges: list[tuple[int, int, int]] = []
    pos = 0
    idx = 0
    while pos < total:
        end = min(total - 1, pos + chunk_size - 1)
        ranges.append((idx, pos, end))
        pos = end + 1
        idx += 1

    # 预创建等长临时文件
    with tmp_path.open("wb") as f:
        check_space(tmp_path.parent, total)
        f.truncate(total)

    lock = threading.Lock()
    downloaded_box = [0]
    max_pct_box = [0.0]
    last_cb_box = [0.0]
    start_t = time.time()
    win_box = [start_t, 0, None]  # [win_t, win_dl, slow_since]
    abort_ev = threading.Event()
    abort_reason = [""]
    fallback_single = [False]
    file_lock = threading.Lock()
    tls = threading.local()

    def _get_session() -> requests.Session:
        sess = getattr(tls, "session", None)
        if sess is None:
            sess = requests.Session()
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=4)
            sess.mount("https://", adapter)
            sess.mount("http://", adapter)
            sess.headers.update({"User-Agent": USER_AGENT})
            tls.session = sess
        return sess

    def _check_cancelled() -> None:
        if stop_flag and stop_flag.is_set():
            raise RuntimeError("用户取消了下载")
        if abort_ev.is_set():
            raise RuntimeError(abort_reason[0] or "下载已中止")

    def _fetch_chunk(item: tuple[int, int, int]) -> None:
        _, s, e = item
        expected_len = e - s + 1
        last_err: Exception | None = None
        req_read_timeout = min(float(timeout), 6.0)
        for _attempt in range(3):
            _check_cancelled()
            chunk_got = 0
            try:
                sess = _get_session()
                with sess.get(
                    final_url,
                    headers={"Range": f"bytes={s}-{e}"},
                    stream=True,
                    timeout=(4.0, req_read_timeout),
                ) as r:
                    if r.status_code == 200 and total > expected_len:
                        fallback_single[0] = True
                        abort_reason[0] = "节点未返回 206 分段响应，回退单流下载"
                        abort_ev.set()
                        raise RuntimeError(abort_reason[0])
                    if r.status_code != 206 and not (r.status_code == 200 and total == expected_len):
                        raise RuntimeError(f"HTTP {r.status_code}")
                    buf = bytearray()
                    for piece in r.iter_content(chunk_size=1024 * 16):
                        _check_cancelled()
                        if not piece:
                            continue
                        buf.extend(piece)
                        if len(buf) > expected_len:
                            fallback_single[0] = True
                            abort_reason[0] = "节点返回数据超出分段范围，回退单流下载"
                            abort_ev.set()
                            raise RuntimeError(abort_reason[0])
                        piece_len = len(piece)
                        chunk_got += piece_len
                        emit_cb = None
                        with lock:
                            downloaded_box[0] += piece_len
                            dl = downloaded_box[0]
                            now = time.time()
                            elapsed = max(now - start_t, 0.05)
                            speed_mb = (dl / (1024 * 1024)) / elapsed
                            pct = min(dl * 100.0 / total, 100.0)
                            if pct > max_pct_box[0]:
                                max_pct_box[0] = pct
                            if (now - last_cb_box[0] >= 0.08) or dl >= total:
                                last_cb_box[0] = now
                                text = (
                                    f"{max_pct_box[0]:.1f}%  ({dl / (1024*1024):.1f} / "
                                    f"{total / (1024*1024):.1f} MB)  {speed_mb:.2f} MB/s"
                                )
                                emit_cb = (max_pct_box[0], text)
                            if slow_abort_mb > 0 and elapsed >= 5.0 and (now - win_box[0]) >= 1.5:
                                recent_mb = ((dl - win_box[1]) / (1024 * 1024)) / max(now - win_box[0], 0.05)
                                win_box[0] = now
                                win_box[1] = dl
                                if recent_mb < slow_abort_mb:
                                    if win_box[2] is None:
                                        win_box[2] = now
                                    elif now - win_box[2] >= slow_grace_sec:
                                        abort_reason[0] = (
                                            f"当前源并发速度低于 {slow_abort_mb:.2f} MB/s（约 {recent_mb:.2f} MB/s），自动切换下一源"
                                        )
                                        abort_ev.set()
                                else:
                                    win_box[2] = None
                        if emit_cb is not None:
                            progress_cb(emit_cb[0], emit_cb[1])
                        _check_cancelled()
                if len(buf) != expected_len:
                    raise RuntimeError(f"分段长度不完整: {len(buf)}/{expected_len}")
                _check_cancelled()
                with file_lock:
                    _check_cancelled()
                    with tmp_path.open("r+b") as out:
                        out.seek(s)
                        out.write(buf)
                return
            except Exception as ex:
                if chunk_got > 0:
                    with lock:
                        downloaded_box[0] = max(0, downloaded_box[0] - chunk_got)
                        win_box[1] = min(win_box[1], downloaded_box[0])
                if (stop_flag and stop_flag.is_set()) or abort_ev.is_set():
                    raise RuntimeError(abort_reason[0] or "用户取消了下载") from None
                last_err = ex
                time.sleep(0.25)
        abort_reason[0] = f"分段 {s}-{e} 下载失败：{last_err}"
        abort_ev.set()
        raise RuntimeError(abort_reason[0])

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    completed_ok = False
    try:
        futs = [pool.submit(_fetch_chunk, item) for item in ranges]
        for fut in concurrent.futures.as_completed(futs):
            fut.result()
        completed_ok = True
        return True
    except Exception:
        abort_ev.set()
        if fallback_single[0] and not (stop_flag and stop_flag.is_set()):
            return False
        raise
    finally:
        abort_ev.set()
        from urllib.parse import urlsplit
        if not (stop_flag and stop_flag.is_set()):
            with _range_lock:
                rate = downloaded_box[0] / max(.01, time.time() - start_t)
                if not completed_ok or rate < 1024**2:
                    _range_limits[urlsplit(url).hostname] = max(2, workers // 2)
                elif rate > 5 * 1024**2:
                    _range_limits[urlsplit(url).hostname] = min(32, max(8, workers * 2))
        if completed_ok:
            pool.shutdown(wait=True)
        else:
            pool.shutdown(wait=True, cancel_futures=True)


def download_file_with_fallback(
    urls: list[str],
    dest: Path,
    progress_cb,
    log_cb,
    expected_sha1: str | None = None,
    timeout: int = 20,
    stop_flag: threading.Event | None = None,
    min_speed_mb: float = 1.0,
    slow_grace_sec: float = 5.0,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_suffix(dest.suffix + ".part")

    # 并发测延迟（TTFB ms），按最低延迟从快到慢排序
    probe_ms: dict[str, float] = {}
    if len(urls) <= 1:
        ordered_urls = list(urls)
    else:
        log_cb(f"[测速] 正在并发测试 {len(urls)} 个下载源的连接延迟...")
        results: list[tuple[float, str]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(urls))) as pool:
            future_map = {pool.submit(_probe_url_latency_ms, u): u for u in urls}
            for fut in concurrent.futures.as_completed(future_map):
                u = future_map[fut]
                try:
                    ms = fut.result()
                except Exception:
                    ms = 0.0
                probe_ms[u] = ms
                results.append((ms, u))
                name = _friendly_source_name(u)
                if ms > 0:
                    log_cb(f"[延迟] {name}：{ms:.0f} ms")
                else:
                    log_cb(f"[延迟] {name}：超时或不可用")
        # 可用源按延迟升序排前面，不可用源排最后兜底
        results.sort(key=lambda x: (0 if x[0] > 0 else 1, x[0] if x[0] > 0 else 999999.0))
        ordered_urls = [u for _, u in results]
        best_ms, best_u = results[0]
        if best_ms > 0:
            log_cb(f"[择优] 自动选用最低延迟源：{_friendly_source_name(best_u)}（{best_ms:.0f} ms）")

    last_err: Exception | None = None

    for idx, url in enumerate(ordered_urls, 1):
        if stop_flag and stop_flag.is_set():
            raise RuntimeError("用户取消了下载")
        tmp_path = dest.with_suffix(f"{dest.suffix}.part.{idx}")
        remaining = ordered_urls[idx:]
        has_fallback = bool(remaining)
        next_has_live = any(probe_ms.get(u, 0.0) > 0 for u in remaining)
        try:
            log_cb(f"[下载 {idx}/{len(ordered_urls)}] {_friendly_source_name(url)}：{url}")
            # 大文件优先尝试 32 线程并发 Range 分段下载，显著突破单连接限速
            slow_abort_mb = (min_speed_mb if next_has_live else 0.08) if has_fallback else 0.0
            used_parallel = _parallel_range_download(
                url,
                tmp_path,
                progress_cb,
                log_cb,
                timeout=timeout,
                stop_flag=stop_flag,
                workers=32,
                slow_abort_mb=slow_abort_mb,
                slow_grace_sec=slow_grace_sec,
            )
            if not used_parallel:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    total_header = resp.headers.get("Content-Length")
                    total = int(total_header) if total_header and total_header.isdigit() else 0
                    check_space(tmp_path.parent, total)
                    downloaded = 0
                    start_t = time.time()
                    win_t = start_t
                    win_bytes = 0
                    slow_since: float | None = None
                    with tmp_path.open("wb") as out:
                        while True:
                            if stop_flag and stop_flag.is_set():
                                raise RuntimeError("用户取消了下载")
                            chunk = resp.read(1024 * 128)
                            if not chunk:
                                break
                            out.write(chunk)
                            downloaded += len(chunk)
                            win_bytes += len(chunk)
                            now = time.time()
                            elapsed = max(now - start_t, 0.05)
                            speed_mb = (downloaded / (1024 * 1024)) / elapsed

                            if has_fallback and elapsed > 3.0 and (now - win_t) >= 1.5:
                                recent_mb = (win_bytes / (1024 * 1024)) / max(now - win_t, 0.05)
                                win_t = now
                                win_bytes = 0
                                threshold = min_speed_mb if next_has_live else 0.08
                                if recent_mb < threshold:
                                    if slow_since is None:
                                        slow_since = now
                                    elif now - slow_since >= slow_grace_sec:
                                        raise RuntimeError(
                                            f"当前源速度低于 {threshold:.2f} MB/s（约 {recent_mb:.2f} MB/s），自动切换下一源"
                                        )
                                else:
                                    slow_since = None

                            if total > 0:
                                pct = min(downloaded * 100.0 / total, 100.0)
                                text = (
                                    f"{pct:.1f}%  ({downloaded / (1024*1024):.1f} / "
                                    f"{total / (1024*1024):.1f} MB)  {speed_mb:.2f} MB/s"
                                )
                            else:
                                pct = 50.0
                                text = f"已下载 {downloaded / (1024*1024):.1f} MB  {speed_mb:.2f} MB/s"
                            progress_cb(pct, text)

            if stop_flag and stop_flag.is_set():
                raise RuntimeError("用户取消了下载")
            if not used_parallel and (not downloaded or (total and downloaded != total)):
                raise RuntimeError("下载中断，文件长度不完整")
            if expected_sha1:
                actual = sha1_of_file(tmp_path)
                if actual.lower() != expected_sha1.lower():
                    tmp_path.unlink(missing_ok=True)
                    raise RuntimeError("文件校验失败 (SHA1 不匹配)，将尝试下一个源")

            if dest.suffix.lower() == ".zip":
                with tmp_path.open("rb") as zchk:
                    if zchk.read(4) != b"PK\x03\x04":
                        raise RuntimeError("下载到的 ZIP 文件头异常（可能被网络认证页拦截），将尝试下一个源")

            tmp_path.replace(dest)
            progress_cb(100.0, "下载完成")
            return
        except DiskSpaceError:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        except Exception as e:
            last_err = e
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            if stop_flag and stop_flag.is_set():
                raise RuntimeError("用户取消了下载") from None
            log_cb(f"[提示] 当前源未完成：{e}")

    raise RuntimeError(f"所有下载源均失败：{last_err}")


_install_lock = threading.Lock()


def install_java(root, major, progress, log, cancel=None):
    """Share a single verified runtime installation between server and client."""
    with _install_lock:
        if cancel and cancel.is_set():
            raise RuntimeError("部署已取消")
        existing = pick_best_java(find_local_javas(root), major)
        if existing:
            return existing
        urls = resolve_java_download_urls(major, log)
        if not urls:
            raise RuntimeError(f"无法获取 Java {major} 下载地址")
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root, prefix=".mc-jre-", ignore_cleanup_errors=True) as temp:
            archive = Path(temp) / "java.zip"
            stage = Path(temp) / "runtime"
            download_file_with_fallback(urls, archive, progress, log, timeout=25, stop_flag=cancel)
            progress(95, f"正在解压 Java {major}...")
            stage.mkdir(parents=True, exist_ok=True)
            stage_root = stage.resolve()
            with zipfile.ZipFile(archive) as zf:
                check_space(root, sum(i.file_size for i in zf.infolist()))
                for member in zf.infolist():
                    if cancel and cancel.is_set():
                        raise RuntimeError("已取消 Java 安装")
                    dest_p = (stage / member.filename).resolve()
                    if not dest_p.is_relative_to(stage_root):
                        raise RuntimeError("Java 安装包包含非法路径，已中止解压")
                    zf.extract(member, stage)
            exe = next(stage.rglob("bin/java.exe"), None)
            if not exe or parse_java_major(exe) != major:
                raise RuntimeError(f"Java {major} 安装包不完整或版本不匹配")
            jre_home = exe.parent.parent
            target = root / f"jre-{major}"
            if target.exists():
                target = root / f"jre-{major}-{uuid.uuid4().hex[:8]}"
            jre_home.rename(target)
            return target / "bin" / "java.exe"


def _clean_java_env() -> dict[str, str]:
    env = os.environ.copy()
    for bad in ("_JAVA_OPTIONS", "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS"):
        env.pop(bad, None)
    return env


def parse_java_major(java_exe: Path) -> int | None:
    if not java_exe.exists():
        return None
    try:
        startupinfo = None
        creationflags = 0
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            creationflags = subprocess.CREATE_NO_WINDOW
        proc = subprocess.run(
            [str(java_exe), "-version"],
            capture_output=True,
            text=True,
            timeout=6,
            env=_clean_java_env(),
            startupinfo=startupinfo,
            creationflags=creationflags,
            encoding="utf-8",
            errors="replace",
        )
        output = (proc.stderr or "") + "\n" + (proc.stdout or "")
        m = re.search(r'version\s+"(\d+)(?:\.(\d+))?', output)
        if not m:
            return None
        first = int(m.group(1))
        second = int(m.group(2)) if m.group(2) else 0
        return second if first == 1 and second > 0 else first
    except Exception:
        return None


def java_binary(exe):
    """Resolve Windows Java shims before monitoring or terminating the JVM."""
    exe = Path(exe)
    if (exe.parent / "server" / "jvm.dll").is_file() or os.name != "nt":
        return exe
    try:
        p = subprocess.run([str(exe), "-Dfile.encoding=UTF-8", "-XshowSettings:properties", "-version"],
                           capture_output=True, timeout=6, env=_clean_java_env(),
                           creationflags=subprocess.CREATE_NO_WINDOW)
        match = re.search(r"(?m)^\s*java\.home = (.+)$", p.stderr.decode("utf-8", "replace"))
        if match:
            actual = Path(match[1].strip()) / "bin" / "java.exe"
            if actual.is_file():
                return actual
    except (OSError, subprocess.TimeoutExpired):
        pass
    return exe


def find_local_javas(runtime_root: Path) -> list[tuple[int, Path]]:
    """扫描本机和工具便携 runtime 目录中的 Java，返回 [(主版本, java.exe路径), ...]"""
    candidates: list[Path] = []

    which_java = shutil.which("java")
    if which_java:
        candidates.append(Path(which_java))

    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        candidates.append(Path(java_home) / "bin" / "java.exe")

    if os.name == "nt":
        try:
            import winreg
            reg_keys = (
                r"SOFTWARE\JavaSoft\Java Development Kit",
                r"SOFTWARE\JavaSoft\Java Runtime Environment",
                r"SOFTWARE\JavaSoft\JDK",
                r"SOFTWARE\Eclipse Adoptium\JDK",
                r"SOFTWARE\Eclipse Adoptium\JRE",
            )
            for rk in reg_keys:
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rk) as base_k:
                        i = 0
                        while True:
                            try:
                                sub = winreg.EnumKey(base_k, i)
                                i += 1
                            except OSError:
                                break
                            try:
                                with winreg.OpenKey(base_k, sub) as sk:
                                    for val_name in ("JavaHome", ""):
                                        try:
                                            val, _ = winreg.QueryValueEx(sk, val_name)
                                            if val:
                                                candidates.append(Path(val) / "bin" / "java.exe")
                                        except OSError:
                                            continue
                            except OSError:
                                continue
                except OSError:
                    continue
        except ImportError:
            pass

    appdata = os.environ.get("APPDATA")
    search_roots = [
        runtime_root,
        Path(r"C:\Program Files\Eclipse Adoptium"),
        Path(r"C:\Program Files\Java"),
        Path(r"C:\Program Files\Microsoft"),
        Path(r"C:\Program Files\Zulu"),
        Path(r"C:\Program Files\BellSoft"),
        Path(r"C:\Program Files (x86)\Java"),
    ]
    if appdata:
        search_roots.append(Path(appdata) / ".minecraft" / "runtime")
    for root in search_roots:
        if not root.exists():
            continue
        try:
            for p in root.glob("*/bin/java.exe"):
                if not any(part.startswith(".") for part in p.relative_to(root).parts):
                    candidates.append(p)
            for p in root.glob("*/*/bin/java.exe"):
                if not any(part.startswith(".") for part in p.relative_to(root).parts):
                    candidates.append(p)
        except Exception:
            pass

    seen: set[str] = set()
    found: list[tuple[int, Path]] = []
    for exe in candidates:
        key = str(exe.resolve()).lower() if exe.exists() else str(exe).lower()
        if key in seen:
            continue
        seen.add(key)
        ver = parse_java_major(exe)
        if ver:
            found.append((ver, exe))
    found.sort(key=lambda x: x[0], reverse=True)
    return found


def guess_required_java_major(version: str) -> int:
    """离线或版本清单未就绪时，按 MC 原版版本号规律精确估算所需 Java 主版本"""
    v = (version or "").strip()
    ms = re.match(r"^(\d{2})w(\d{2})", v)
    if ms:
        yy, ww = int(ms.group(1)), int(ms.group(2))
        if yy >= 26:
            return 25
        if yy == 25 or (yy == 24 and ww >= 14):
            return 21
        if yy >= 22 or (yy == 21 and ww >= 19):
            return 17
        return 8
    m = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?", v)
    if not m:
        return 21
    maj = int(m.group(1))
    mino = int(m.group(2))
    patch = int(m.group(3)) if m.group(3) else 0
    if maj >= 26:
        return 25
    if maj == 1:
        if mino >= 21 or (mino == 20 and patch >= 5):
            return 21
        if mino >= 17:
            return 17
        return 8
    return 21


def pick_best_java(found: list[tuple[int, Path]], required_major: int) -> Path | None:
    """严格精确匹配所需 Java 主版本，避免跨大版本（如用 Java 25 跑 1.21）出现兼容性报错"""
    for ver, exe in found:
        if ver == required_major:
            return exe
    return None


def resolve_java_download_urls(required_major: int, log_cb) -> list[str]:
    """按国内优先顺序解析便携版 Windows x64 JRE 下载直链"""
    urls: list[str] = []

    # 1) 清华大学 TUNA Adoptium 镜像（国内高速，免代理）
    tuna_dir = f"https://mirrors.tuna.tsinghua.edu.cn/Adoptium/{required_major}/jre/x64/windows/"
    try:
        log_cb(f"正在查询清华镜像 Java {required_major} ...")
        html = http_get_text(tuna_dir, timeout=10)
        zips = re.findall(r'href="([^"]*windows_hotspot[^"]*\.zip)"', html, flags=re.I)
        if zips:
            latest_zip = sorted(zips, key=lambda s: [int(n) for n in re.findall(r"\d+", s)])[-1]
            urls.append(urllib.parse.urljoin(tuna_dir, latest_zip))
    except Exception as e:
        log_cb(f"[提示] 清华镜像查询跳过：{e}")

    # 2) Adoptium 官方 API v3
    api_url = (
        f"https://api.adoptium.net/v3/assets/latest/{required_major}/hotspot"
        f"?architecture=x64&image_type=jre&os=windows"
    )
    try:
        log_cb(f"正在查询 Adoptium 官方 Java {required_major} ...")
        data = http_get_json(api_url, timeout=12)
        if isinstance(data, list) and data:
            link = data[0].get("binary", {}).get("package", {}).get("link")
            if link:
                # 若是 GitHub 链接，前插两个常用公开加速源作为尝试
                urls.append(link)
    except Exception as e:
        log_cb(f"[提示] Adoptium 官方接口查询失败：{e}")

    # 去重
    dedup: list[str] = []
    for u in urls:
        if u not in dedup:
            dedup.append(u)
    return dedup


def detect_radmin_and_lan_ips() -> tuple[str | None, str | None, str | None]:
    """
    精准检测 Radmin VPN 真实状态：
    由于 Radmin 关闭界面后虚拟网卡和 RvControlSvc 仍可能保持 Up 并保留历史 26.x.x.x IP，
    必须同时检测 Radmin 图形客户端进程 (RvRvpnGui / RvGui) 是否运行。
    返回 (active_radmin_ip, cached_radmin_ip, lan_ip)
    """
    ips: list[str] = []
    radmin_gui_running = False
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except Exception:
        pass

    if os.name == "nt":
        try:
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            for img in ("RvRvpnGui.exe", "RadminVPN.exe"):
                tp = subprocess.run(
                    ["tasklist", "/FI", f"IMAGENAME eq {img}", "/NH"],
                    capture_output=True, text=True, timeout=3,
                    startupinfo=startupinfo, creationflags=subprocess.CREATE_NO_WINDOW,
                    encoding="gbk", errors="replace",
                )
                if img.lower() in (tp.stdout or "").lower():
                    radmin_gui_running = True
                    break
        except Exception:
            pass
        try:
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            ps_script = (
                "$ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
                "Where-Object { $_.InterfaceAlias -notmatch 'VMware|VirtualBox|vEthernet|TAP|TUN|Loopback' } | "
                "Select-Object -ExpandProperty IPAddress; "
                "foreach ($i in $ips) { Write-Output ('IP=' + $i) }"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=6,
                startupinfo=startupinfo,
                creationflags=subprocess.CREATE_NO_WINDOW,
                encoding="utf-8",
                errors="replace",
            )
            for line in proc.stdout.splitlines():
                s = line.strip()
                if s.startswith("IP="):
                    ip = s.split("=", 1)[1].strip()
                    if ip and re.match(r"^\d+\.\d+\.\d+\.\d+$", ip) and not ip.startswith("127."):
                        if ip not in ips:
                            ips.append(ip)
        except Exception:
            pass

    def _is_rfc1918_172(addr: str) -> bool:
        parts = addr.split(".")
        return len(parts) == 4 and parts[0] == "172" and parts[1].isdigit() and 16 <= int(parts[1]) <= 31

    def _is_private_lan(addr: str) -> bool:
        return addr.startswith("192.168.") or addr.startswith("10.") or _is_rfc1918_172(addr)

    route_lan = None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as us:
            us.settimeout(0.3)
            us.connect(("223.5.5.5", 80))
            cand = us.getsockname()[0]
            if _is_private_lan(cand):
                route_lan = cand
    except Exception:
        pass

    raw_radmin_ip = next((ip for ip in ips if ip.startswith("26.")), None)
    active_radmin_ip = raw_radmin_ip if (raw_radmin_ip and radmin_gui_running) else None
    cached_radmin_ip = raw_radmin_ip if (raw_radmin_ip and not radmin_gui_running) else None
    lan_ip = (
        route_lan
        or next((ip for ip in ips if ip.startswith("192.168.")), None)
        or next((ip for ip in ips if ip.startswith("10.")), None)
        or next((ip for ip in ips if _is_rfc1918_172(ip)), None)
    )
    return active_radmin_ip, cached_radmin_ip, lan_ip


def check_firewall_rule(port: int) -> bool:
    if os.name != "nt":
        return True
    rule_name = f"MCQuickServer_TCP_{port}"
    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        proc = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule_name}"],
            capture_output=True,
            text=True,
            timeout=5,
            startupinfo=startupinfo,
            creationflags=subprocess.CREATE_NO_WINDOW,
            encoding="gbk",
            errors="replace",
        )
        out = proc.stdout or ""
        if proc.returncode != 0 or rule_name not in out:
            return False
        if re.search(r"(?:Enabled|启用)\s*:\s*(?:No|否)", out, re.I):
            return False
        if re.search(r"(?:Action|操作)\s*:\s*(?:Block|阻止)", out, re.I):
            return False
        return True
    except Exception:
        return False


def add_firewall_rule_elevated(port: int) -> None:
    """触发 Windows 原生 UAC 弹窗放行 TCP 端口"""
    p = int(port)
    if not 1 <= p <= 65535:
        raise ValueError("端口号无效（需在 1～65535 之间）")
    rule_name = f"MCQuickServer_TCP_{p}"
    # 先删同名旧规则再建新规则，避免重复堆积
    netsh_cmd = (
        f'netsh advfirewall firewall delete rule name="{rule_name}" >nul 2>&1 & '
        f'netsh advfirewall firewall add rule name="{rule_name}" '
        f'dir=in action=allow protocol=TCP localport={p} profile=any'
    )
    ps_cmd = (
        f"$p = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c {netsh_cmd}' -Verb RunAs -Wait -PassThru; "
        f"if (-not $p) {{ exit 1 }}; exit $p.ExitCode"
    )
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        timeout=60,
        startupinfo=startupinfo,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if proc.returncode != 0 or not check_firewall_rule(p):
        raise RuntimeError("未授予管理员权限，或系统防火墙规则添加失败")


def is_modern_snake_gamerules(version: str) -> bool:
    """判断版本是否使用 1.21.11+ / 26.x 的 snake_case 注册表游戏规则名"""
    v = (version or "").strip()
    m = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?", v)
    if not m:
        return False
    maj = int(m.group(1))
    mino = int(m.group(2))
    patch = int(m.group(3)) if m.group(3) else 0
    if maj >= 26:
        return True
    if maj == 1 and (mino > 21 or (mino == 21 and patch >= 11)):
        return True
    return False


GAMERULE_DEFS: list[dict] = [
    {
        "key": "keep_inventory",
        "legacy": "keepInventory",
        "modern": "keep_inventory",
        "type": "bool",
        "default": False,
        "label": "死亡不掉落",
        "desc": "死亡后保留背包与装备",
    },
    {
        "key": "one_player_sleep",
        "legacy": "playersSleepingPercentage",
        "modern": "players_sleeping_percentage",
        "type": "sleep_pct",
        "default": False,
        "label": "一人睡觉跳过黑夜",
        "desc": "任意 1 名玩家躺床即可天亮（1.17+）",
    },
    {
        "key": "pvp",
        "legacy": None,
        "modern": "pvp",
        "type": "bool",
        "default": True,
        "label": "允许玩家互打 (PVP)",
        "desc": "关闭后朋友之间不会误伤（26.x/1.21.11+ 热生效）",
    },
    {
        "key": "mob_griefing",
        "legacy": "mobGriefing",
        "modern": "mob_griefing",
        "type": "bool",
        "default": True,
        "label": "允许生物破坏方块",
        "desc": "关闭可防苦力怕炸家、末影人搬方块",
    },
    {
        "key": "immediate_respawn",
        "legacy": "doImmediateRespawn",
        "modern": "immediate_respawn",
        "type": "bool",
        "default": False,
        "label": "死亡立即重生",
        "desc": "跳过死亡界面，直接回到出生点",
    },
    {
        "key": "advance_time",
        "legacy": "doDaylightCycle",
        "modern": "advance_time",
        "type": "bool",
        "default": True,
        "label": "昼夜更替",
        "desc": "关闭后时间静止（适合建筑/拍照）",
    },
    {
        "key": "advance_weather",
        "legacy": "doWeatherCycle",
        "modern": "advance_weather",
        "type": "bool",
        "default": True,
        "label": "天气变化",
        "desc": "关闭后不再自动下雨或雷暴",
    },
    {
        "key": "spawn_phantoms",
        "legacy": "doInsomnia",
        "modern": "spawn_phantoms",
        "type": "bool",
        "default": True,
        "label": "生成幻翼",
        "desc": "关闭后长期不睡觉也不会被幻翼骚扰",
    },
    {
        "key": "fire_damage",
        "legacy": "fireDamage",
        "modern": "fire_damage",
        "type": "bool",
        "default": True,
        "label": "火焰与岩浆伤害",
        "desc": "关闭后不会受到火焰/岩浆灼烧伤害",
    },
    {
        "key": "fall_damage",
        "legacy": "fallDamage",
        "modern": "fall_damage",
        "type": "bool",
        "default": True,
        "label": "摔落伤害",
        "desc": "关闭后从高处跳下不掉血",
    },
]


def format_gamerule_command(rule_key: str, value: bool, version: str) -> str | None:
    """按 MC 版本生成对应的 gamerule 控制台指令（不带斜杠），不支持则返回 None"""
    rdef = next((d for d in GAMERULE_DEFS if d["key"] == rule_key), None)
    if not rdef:
        return None
    modern = is_modern_snake_gamerules(version)
    v = (version or "").strip()
    m = re.match(r"^(\d+)\.(\d+)", v)
    if rule_key == "one_player_sleep" and m and int(m.group(1)) == 1 and int(m.group(2)) < 17:
        return None
    rname = rdef["modern"] if modern else rdef["legacy"]
    if not rname:
        return None
    if rdef["type"] == "sleep_pct":
        val_str = "1" if value else "100"
    else:
        val_str = "true" if value else "false"
    return f"gamerule {rname} {val_str}"


def _read_props_text(path: Path) -> str:
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


def _encode_properties_unicode(text: str) -> str:
    """将中文/emoji/反斜杠转为 Java .properties 兼容转义，避免乱码或续行吞配置"""
    cleaned = str(text or "").replace("\r", " ").replace("\n", " ").strip()
    out: list[str] = []
    for idx, ch in enumerate(cleaned):
        cp = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif idx == 0 and ch == " ":
            out.append("\\ ")
        elif cp < 128:
            out.append(ch)
        elif cp <= 0xFFFF:
            out.append(f"\\u{cp:04x}")
        else:
            cp_adj = cp - 0x10000
            hi = 0xD800 + (cp_adj >> 10)
            lo = 0xDC00 + (cp_adj & 0x3FF)
            out.append(f"\\u{hi:04x}\\u{lo:04x}")
    return "".join(out)


def _decode_properties_unicode(raw: str) -> str:
    """单遍还原 Java .properties 转义（\\\\、\\uXXXX、\\:、\\=、\\!、\\# 等）"""
    s = str(raw or "")
    out: list[str] = []
    i = 0
    n = len(s)
    simple = {"t": "\t", "n": "\n", "r": "\r", "f": "\f", "\\": "\\", ":": ":", "=": "=", "!": "!", "#": "#", " ": " "}
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n:
            nxt = s[i + 1]
            if nxt == "u" and i + 6 <= n:
                hx = s[i + 2:i + 6]
                if re.fullmatch(r"[0-9a-fA-F]{4}", hx):
                    out.append(chr(int(hx, 16)))
                    i += 6
                    continue
            if nxt in simple:
                out.append(simple[nxt])
                i += 2
                continue
        out.append(ch)
        i += 1
    decoded = "".join(out)
    try:
        decoded = decoded.encode("utf-16", "surrogatepass").decode("utf-16")
    except Exception:
        pass
    return decoded


_PROP_KV_LINE = re.compile(r"^[ \t\f]*([^#!:=\s]+)[ \t\f]*[=:][ \t\f]*(.*)$")


def read_server_properties(props_path: Path) -> dict:
    """读取 server.properties 并返回常用可视化配置字段"""
    raw_map: dict[str, str] = {}
    if props_path.exists():
        try:
            for line in _read_props_text(props_path).splitlines():
                s = line.strip()
                if not s or s.startswith("#") or s.startswith("!"):
                    continue
                m = _PROP_KV_LINE.match(line)
                if m:
                    raw_map[m.group(1).strip()] = m.group(2).strip()
        except Exception:
            pass

    def _to_int(key: str, default: int) -> int:
        val = raw_map.get(key, "")
        try:
            return int(val)
        except Exception:
            return default

    def _to_bool(key: str, default: bool) -> bool:
        val = raw_map.get(key, "").lower()
        if val in ("true", "1", "yes"):
            return True
        if val in ("false", "0", "no"):
            return False
        return default

    pwe = _to_int("pause-when-empty-seconds", 0)
    return {
        "difficulty": raw_map.get("difficulty", "easy") or "easy",
        "gamemode": raw_map.get("gamemode", "survival") or "survival",
        "pvp": _to_bool("pvp", True),
        "max_players": max(1, min(100, _to_int("max-players", 20))),
        "view_distance": max(2, min(32, _to_int("view-distance", 10))),
        "simulation_distance": max(2, min(32, _to_int("simulation-distance", 10))),
        "allow_flight": _to_bool("allow-flight", False),
        "spawn_protection": max(0, min(64, _to_int("spawn-protection", 16))),
        "pause_when_empty": max(0, pwe),
        "motd": _decode_properties_unicode(raw_map.get("motd", "A Minecraft Server")),
    }


# Java properties allow "key=value", "key:value" and whitespace separators.
_WHITELIST_LINE = re.compile(r"^[ \t\f]*white-list(?:[ \t\f]*[=:][ \t\f]*|[ \t\f]+|$)(.*)$")


def whitelist_setting(path: Path) -> bool | None:
    if not path.is_file():
        return None
    value = None
    for line in _read_props_text(path).splitlines():
        match = _WHITELIST_LINE.match(line)
        if match:
            value = {"true": True, "false": False}.get(match[1].strip().lower())
    return value


def set_whitelist_setting(path: Path, enabled: bool) -> None:
    lines = _read_props_text(path).splitlines() if path.exists() else []
    lines = [line for line in lines if not _WHITELIST_LINE.match(line)]
    lines.append("white-list=" + str(enabled).lower())
    atomic_text(path, "\n".join(lines) + "\n")


def edit_offline_whitelist(path: Path, name: str, add: bool) -> None:
    """Match vanilla Java's case-sensitive OfflinePlayer identity, not a Mojang profile."""
    if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", name):
        raise ValueError("角色名格式不正确")
    original = path.read_bytes() if path.is_file() else b"[]"
    try:
        entries = json.loads((original.decode("utf-8-sig") if original.strip() else "[]"))
    except json.JSONDecodeError:
        raise ValueError("白名单文件格式异常，已取消修改")
    if not isinstance(entries, list) or not all(isinstance(row, dict) and
            isinstance(row.get("name"), str) and isinstance(row.get("uuid"), str) for row in entries):
        raise ValueError("白名单文件格式异常，已取消修改")
    digest = hashlib.md5(("OfflinePlayer:" + name).encode("utf-8"), usedforsecurity=False).digest()
    identity = str(uuid.UUID(bytes=digest, version=3))
    kept = [row for row in entries if row["name"] != name and row["uuid"] != identity]
    if add:
        kept.append({"name": name, "uuid": identity})
    if entries == kept:
        return
    if path.exists():
        if original != path.read_bytes():
            raise ValueError("白名单发生变化，请刷新后重试")
        atomic_text(path.with_suffix(".json.bak"), original.decode("utf-8-sig"))
    atomic_text(path, json.dumps(kept, ensure_ascii=False, indent=2))


def update_server_properties(
    props_path: Path,
    port: int,
    online_mode: bool,
    extra_props: dict | None = None,
) -> None:
    lines: list[str] = []
    if props_path.exists():
        lines = _read_props_text(props_path).splitlines()
    kv: dict[str, str] = {
        "server-port": str(port),
        "online-mode": "true" if online_mode else "false",
    }
    if not props_path.exists() or not lines:
        kv.update({"white-list": "false", "enforce-whitelist": "false"})
    elif not online_mode and not any(_WHITELIST_LINE.match(line) for line in lines):
        # 26.3+ defaults to an enabled whitelist even for a partially configured server.
        kv["white-list"] = "false"
    if extra_props:
        def _ei(k: str, default: int) -> int:
            try:
                return int(extra_props[k])
            except (TypeError, ValueError):
                return default
        if "difficulty" in extra_props and extra_props["difficulty"] in ("peaceful", "easy", "normal", "hard"):
            kv["difficulty"] = str(extra_props["difficulty"])
        if "gamemode" in extra_props and extra_props["gamemode"] in ("survival", "creative", "adventure", "spectator"):
            kv["gamemode"] = str(extra_props["gamemode"])
        if "pvp" in extra_props:
            kv["pvp"] = "true" if extra_props["pvp"] else "false"
        if "max_players" in extra_props:
            kv["max-players"] = str(max(1, min(100, _ei("max_players", 20))))
        if "view_distance" in extra_props:
            kv["view-distance"] = str(max(2, min(32, _ei("view_distance", 10))))
        if "simulation_distance" in extra_props:
            kv["simulation-distance"] = str(max(2, min(32, _ei("simulation_distance", 10))))
        if "allow_flight" in extra_props:
            kv["allow-flight"] = "true" if extra_props["allow_flight"] else "false"
        if "spawn_protection" in extra_props:
            kv["spawn-protection"] = str(max(0, min(64, _ei("spawn_protection", 16))))
        if "pause_when_empty" in extra_props:
            kv["pause-when-empty-seconds"] = str(max(0, min(3600, _ei("pause_when_empty", 0))))
        if "motd" in extra_props:
            kv["motd"] = _encode_properties_unicode(str(extra_props["motd"]))
        if "max-tick-time" in extra_props:
            kv["max-tick-time"] = str(extra_props["max-tick-time"])
        if "server-ip" in extra_props:
            kv["server-ip"] = str(extra_props["server-ip"])

    handled: set[str] = set()
    new_lines: list[str] = []
    for line in lines:
        s = line.strip()
        if s and not s.startswith("#") and not s.startswith("!"):
            m = _PROP_KV_LINE.match(line)
            if m:
                k = m.group(1).strip()
                if k in kv:
                    new_lines.append(f"{k}={kv[k]}")
                    handled.add(k)
                    continue
        new_lines.append(line)
    for k, v in kv.items():
        if k not in handled:
            new_lines.append(f"{k}={v}")
    atomic_text(props_path, "\n".join(new_lines) + "\n")


def write_eula(server_dir: Path) -> None:
    (server_dir / "eula.txt").write_text(
        "# Generated by MCQuickServer\neula=true\n",
        encoding="utf-8",
    )


def write_start_bat(server_dir: Path, java_exe: Path, jar_name: str, mem_gb: int) -> None:
    bat_content = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        f"title MC Server ({jar_name})\r\n"
        'cd /d "%~dp0"\r\n'
        f'"{java_exe}" -Xms1G -Xmx{mem_gb}G -jar "{jar_name}" nogui\r\n'
        "pause\r\n"
    )
    (server_dir / "start_server.bat").write_bytes(bat_content.encode("utf-8"))


_WIN_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_instance_name(name: str) -> str:
    """将存档名转换为安全的 Windows 文件夹名（拦截保留设备名并限制长度）"""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name.strip()).strip(". ")
    cleaned = cleaned[:48].rstrip(". ")
    if not cleaned:
        return "my_server"
    stem = cleaned.split(".", 1)[0].upper()
    if stem in _WIN_RESERVED_NAMES:
        cleaned = f"mc_{cleaned}"[:48].rstrip(". ")
    return cleaned or "my_server"


def write_instance_meta(server_dir: Path, meta: dict) -> None:
    server_dir.mkdir(parents=True, exist_ok=True)
    atomic_text(server_dir / "mc_instance.json", json.dumps(meta, ensure_ascii=False, indent=2))


def read_instance_meta(server_dir: Path) -> dict | None:
    meta_path = server_dir / "mc_instance.json"
    if not meta_path.exists():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return None


def scan_instances(server_root: Path) -> list[dict]:
    """扫描服务器根目录下的所有已有存档实例"""
    items: list[dict] = []
    if not server_root.exists():
        return items
    for d in sorted(server_root.iterdir(), key=lambda p: p.name.lower()):
        try:
            if not d.is_dir() or d.name.startswith("."):
                continue
            meta = read_instance_meta(d)
            if meta or (d / "server.jar").exists() or (d / "world").exists() or (d / "server.properties").exists():
                import mc_storage
                items.append(mc_storage.normalize(d, meta))
        except (OSError, ValueError, RuntimeError):
            continue
    return items


class InstanceState:
    def __init__(self, key: str, server_dir: Path):
        self.key = key
        self.server_dir = server_dir
        self.proc: subprocess.Popen | None = None
        self.log_lines: list[str] = []
        self.online_players: set[str] = set()
        self.alerted_errors: set[str] = set()

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def append_log(self, line: str) -> None:
        self.log_lines.append(line)
        if len(self.log_lines) > 800:
            self.log_lines = self.log_lines[-800:]


class MCQuickServerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.scale = get_dpi_scale(root)
        self.root.title(APP_TITLE)
        self._apply_responsive_geometry()
        self.root.configure(bg=THEME["bg"])

        self.base_dir = app_base_dir()
        self.user_cfg = load_user_config()
        saved_data_dir = self.user_cfg.get("data_dir", "").strip() if isinstance(self.user_cfg.get("data_dir"), str) else ""
        if saved_data_dir:
            self.data_dir, server_root = normalize_data_and_server_root(Path(saved_data_dir))
        else:
            # 首次运行弹出简洁的路径选择窗口，让用户自选存档与核心文件存放位置
            picked = self._ask_first_run_data_dir()
            self.data_dir, server_root = normalize_data_and_server_root(picked)
            self.user_cfg["data_dir"] = str(self.data_dir)
            save_user_config(self.user_cfg)

        self.runtime_root = self.data_dir / "runtime"
        self.manifest_versions: list[dict] = []
        self.version_map: dict[str, dict] = {}
        self.loading_versions: bool = False
        self.instances: dict[str, InstanceState] = {}
        self.instance_metas: dict[str, dict] = {}
        self.active_key: str = ""
        self.msg_queue: queue.Queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.radmin_ip: str | None = None
        self.cached_radmin_ip: str | None = None
        self.lan_ip: str | None = None

        self.instance_pick_var = tk.StringVar(value="")
        self.instance_name_var = tk.StringVar(value="")
        self.custom_jar_path = tk.StringVar(value="")
        self.custom_java_path = tk.StringVar(value="")
        self.selected_version = tk.StringVar(value="")
        self.show_snapshots = tk.BooleanVar(value=False)
        self.mem_var = tk.StringVar(value="4")
        self.port_var = tk.StringVar(value="25565")
        self.offline_mode_var = tk.BooleanVar(value=True)
        self.eula_var = tk.BooleanVar(value=True)
        self.server_root_var = tk.StringVar(value=str(server_root))
        self.op_name_var = tk.StringVar(value="")
        self.cmd_var = tk.StringVar(value="")
        self.cmd_history: list[str] = []
        self.cmd_hist_idx: int = 0
        self._tab_state: dict = {"prefix_key": None, "matches": [], "idx": 0}
        self._cmd_popup: tk.Toplevel | None = None
        self._cmd_popup_rows: list[tk.Frame] = []
        self._cmd_popup_prefix: str = ""
        self._cmd_popup_matches: list[str] = []
        self._cmd_popup_idx: int = 0

        self._setup_styles()
        self._build_ui()
        self._reload_instances(select_first=True)

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.bind("<Configure>", lambda _e: self._hide_cmd_popup())
        self.root.after(120, self._poll_queue)
        self.root.after(300, self.refresh_network_status)
        self.root.after(400, self.load_versions_async)

    @property
    def server_proc(self) -> subprocess.Popen | None:
        st = self.instances.get(self.active_key)
        return st.proc if st else None

    @property
    def current_server_dir(self) -> Path | None:
        st = self.instances.get(self.active_key)
        return st.server_dir if st else None

    def _get_or_create_state(self, key: str, server_dir: Path) -> InstanceState:
        st = self.instances.get(key)
        if st is None:
            st = InstanceState(key, server_dir)
            self.instances[key] = st
        else:
            st.server_dir = server_dir
        return st

    def _ask_first_run_data_dir(self) -> Path:
        """首次启动弹窗：让用户自选存档与核心文件的存放位置（避免弄乱桌面）"""
        default_dir = default_recommended_data_dir()
        chosen = {"path": default_dir}

        self.root.withdraw()
        dlg = tk.Toplevel(self.root)
        dlg.title("首次使用 - 选择存放位置")
        dlg.configure(bg=THEME["surface"])
        dlg.resizable(False, False)
        s = self.S
        w, h = s(580), s(250)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        dlg.geometry(f"{w}x{h}+{(sw - w)//2}+{(sh - h)//2}")

        tk.Label(
            dlg,
            text="请选择服务器存档与核心文件的存放位置",
            bg=THEME["surface"],
            fg=THEME["text"],
            font=("Microsoft YaHei UI", 12, "bold"),
            anchor="w",
        ).pack(fill="x", padx=s(22), pady=(s(20), s(6)))

        tk.Label(
            dlg,
            text="存档（servers）和自动下载的便携 Java（runtime）都会统一放在这里，\n不会弄乱你的桌面。以后也可以在主界面点「浏览」随时更换。",
            bg=THEME["surface"],
            fg=THEME["text_dim"],
            font=("Microsoft YaHei UI", 9),
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=s(22), pady=(0, s(14)))

        path_var = tk.StringVar(value=str(default_dir))
        row = tk.Frame(dlg, bg=THEME["surface"])
        row.pack(fill="x", padx=s(22), pady=(0, s(20)))
        self._make_entry(row, path_var).pack(
            side="left", fill="x", expand=True, padx=(0, s(8)), ipady=s(5)
        )

        def browse():
            d = filedialog.askdirectory(parent=dlg, initialdir=path_var.get() or str(default_dir))
            if d:
                path_var.set(d)

        self._make_btn(
            row, "浏览...", browse, border=THEME["border_hi"], padx=14, pady=5
        ).pack(side="right")

        btn_row = tk.Frame(dlg, bg=THEME["surface"])
        btn_row.pack(fill="x", padx=s(22))

        def confirm():
            raw = path_var.get().strip()
            p = Path(raw) if raw else default_dir
            try:
                p.mkdir(parents=True, exist_ok=True)
            except Exception as e:
                messagebox.showerror("路径无效", f"无法创建该文件夹，请换一个位置：\n{e}", parent=dlg)
                return
            chosen["path"] = p
            dlg.destroy()

        self._make_btn(
            btn_row,
            "确定并开始使用",
            confirm,
            bg=THEME["accent"],
            fg="#052E16",
            hover_bg="#34D399",
            font_size=10,
            bold=True,
            padx=22,
            pady=8,
        ).pack(side="right")

        dlg.protocol("WM_DELETE_WINDOW", confirm)
        dlg.grab_set()
        self.root.wait_window(dlg)
        self.root.deiconify()
        return chosen["path"]

    def S(self, px: int) -> int:
        """按当前屏幕 DPI 等比缩放像素尺寸"""
        return int(round(px * self.scale))

    def _apply_responsive_geometry(self) -> None:
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        # 基准按 1080P (100% 缩放) 设计的 1060x720，随 DPI 等比放大，同时不超过屏幕 92%
        w = min(self.S(1060), int(sw * 0.92))
        h = min(self.S(720), int(sh * 0.90))
        min_w = min(self.S(920), int(sw * 0.88))
        min_h = min(self.S(640), int(sh * 0.85))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(min_w, min_h)

    def _make_btn(
        self,
        parent,
        text: str,
        command,
        bg: str | None = None,
        fg: str | None = None,
        hover_bg: str | None = None,
        font_size: int = 9,
        bold: bool = False,
        padx: int = 10,
        pady: int = 4,
        border: str | None = None,
        state: str = "normal",
    ) -> tk.Button:
        s = self.S
        bg_c = bg or THEME["surface_hi"]
        fg_c = fg or THEME["text"]
        hov_c = hover_bg or "#2B3B55"
        bd_c = border or bg_c
        weight = "bold" if bold else "normal"
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg_c,
            fg=fg_c,
            activebackground=hov_c,
            activeforeground=fg_c,
            disabledforeground="#64748B",
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=bd_c,
            highlightcolor=bd_c,
            padx=s(padx),
            pady=s(pady),
            font=("Microsoft YaHei UI", font_size, weight),
            cursor="hand2",
            state=state,
        )

        def _enter(_e):
            if str(btn["state"]) != "disabled":
                btn.configure(bg=hov_c)

        def _leave(_e):
            if str(btn["state"]) != "disabled":
                btn.configure(bg=bg_c)

        btn.bind("<Enter>", _enter)
        btn.bind("<Leave>", _leave)
        return btn

    def _make_entry(self, parent, textvariable, width: int = 0, font_family: str = "Microsoft YaHei UI", font_size: int = 9) -> tk.Entry:
        kw: dict = {
            "textvariable": textvariable,
            "bg": THEME["surface_alt"],
            "fg": THEME["text"],
            "insertbackground": THEME["text"],
            "relief": "flat",
            "bd": 0,
            "highlightthickness": 1,
            "highlightbackground": THEME["border"],
            "highlightcolor": THEME["blue"],
            "font": (font_family, font_size),
        }
        if width > 0:
            kw["width"] = width
        return tk.Entry(parent, **kw)

    def _setup_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Dark.Horizontal.TProgressbar",
            thickness=self.S(8),
            troughcolor=THEME["surface_hi"],
            background=THEME["accent"],
            bordercolor=THEME["surface_hi"],
            lightcolor=THEME["accent"],
            darkcolor=THEME["accent"],
        )
        style.configure(
            "Dark.TCombobox",
            fieldbackground=THEME["surface_alt"],
            background=THEME["surface_hi"],
            foreground=THEME["text"],
            arrowcolor=THEME["text_dim"],
            bordercolor=THEME["border"],
            lightcolor=THEME["border"],
            darkcolor=THEME["border"],
            padding=self.S(4),
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", THEME["surface_alt"]), ("active", THEME["surface_alt"])],
            foreground=[("readonly", THEME["text"])],
            bordercolor=[("focus", THEME["blue"])],
            arrowcolor=[("active", THEME["text"])],
        )
        style.configure(
            "Dark.Vertical.TScrollbar",
            background=THEME["surface_hi"],
            troughcolor=THEME["console_bg"],
            bordercolor=THEME["console_bg"],
            arrowcolor=THEME["text_dim"],
            width=self.S(10),
        )
        # 下拉弹出菜单暗黑化
        self.root.option_add("*TCombobox*Listbox.background", THEME["surface"])
        self.root.option_add("*TCombobox*Listbox.foreground", THEME["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", THEME["blue_btn"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")
        self.root.option_add("*TCombobox*Listbox.font", ("Microsoft YaHei UI", 9))

    def _build_ui(self) -> None:
        s = self.S
        T = THEME

        # 顶部现代标题栏
        header = tk.Frame(self.root, bg=T["surface_alt"], height=s(68))
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Frame(self.root, bg=T["border"], height=1).pack(fill="x")

        # 像素风 MC 小草块 Logo
        logo = tk.Canvas(header, width=s(36), height=s(36), bg=T["surface_alt"], highlightthickness=0)
        logo.pack(side="left", padx=(s(20), s(12)), pady=s(16))
        logo.create_rectangle(0, 0, s(36), s(36), fill="#5B3A29", outline="#3F271B", width=1)
        logo.create_rectangle(0, 0, s(36), s(12), fill="#10B981", outline="#059669", width=1)
        logo.create_rectangle(s(4), s(12), s(11), s(17), fill="#10B981", outline="")
        logo.create_rectangle(s(18), s(12), s(26), s(19), fill="#10B981", outline="")
        logo.create_rectangle(s(28), s(12), s(34), s(15), fill="#10B981", outline="")

        title_col = tk.Frame(header, bg=T["surface_alt"])
        title_col.pack(side="left", pady=s(10))
        tk.Label(
            title_col,
            text="MC 原版一键开服器",
            bg=T["surface_alt"],
            fg=T["text"],
            font=("Microsoft YaHei UI", 15, "bold"),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            title_col,
            text="v2.0  ·  多存档真多开  ·  智能测速择优  ·  Radmin VPN 联机",
            bg=T["surface_alt"],
            fg=T["text_dim"],
            font=("Microsoft YaHei UI", 8),
            anchor="w",
        ).pack(anchor="w")

        self.status_badge = tk.Label(
            header,
            text="● 未运行",
            bg=T["surface_hi"],
            fg=T["text_dim"],
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=s(14),
            pady=s(6),
            highlightthickness=1,
            highlightbackground=T["border_hi"],
        )
        self.status_badge.pack(side="right", padx=s(20))

        # 主体容器
        body = tk.Frame(self.root, bg=T["bg"])
        body.pack(fill="both", expand=True, padx=s(18), pady=s(14))

        top_row = tk.Frame(body, bg=T["bg"])
        top_row.pack(fill="x")
        top_row.grid_columnconfigure(0, weight=1, uniform="cards")
        top_row.grid_columnconfigure(1, weight=1, uniform="cards")

        # ---------- 左卡片：01 / 存档与核心配置 ----------
        left = tk.Frame(
            top_row, bg=T["surface"], padx=s(16), pady=s(14),
            highlightthickness=1, highlightbackground=T["border"],
        )
        left.grid(row=0, column=0, sticky="nsew", padx=(0, s(9)))

        lh = tk.Frame(left, bg=T["surface"])
        lh.pack(fill="x", pady=(0, s(10)))
        tk.Label(lh, text="01  存档与核心配置", bg=T["surface"], fg=T["text"], font=("Microsoft YaHei UI", 11, "bold")).pack(side="left")
        tk.Label(lh, text="Vanilla · 自动配 Java", bg=T["surface"], fg=T["blue"], font=("Microsoft YaHei UI", 8)).pack(side="right")

        # 我的存档切换 + 新建 + 删除
        r0 = tk.Frame(left, bg=T["surface"])
        r0.pack(fill="x", pady=s(4))
        tk.Label(r0, text="我的存档", bg=T["surface"], fg=T["text_dim"], font=("Microsoft YaHei UI", 9), width=9, anchor="w").pack(side="left")
        self.instance_combo = ttk.Combobox(r0, textvariable=self.instance_pick_var, width=14, state="readonly", style="Dark.TCombobox")
        self.instance_combo.pack(side="left", fill="x", expand=True, padx=(0, s(6)))
        self.instance_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_select_instance())
        self._make_btn(
            r0, "+ 新建", self.new_instance,
            bg=T["blue_bg"], fg="#93C5FD", hover_bg="#1E3A8A",
            border="#1E40AF", bold=True, padx=10, pady=3
        ).pack(side="left", padx=(0, s(5)))
        self._make_btn(
            r0, "删除", self.delete_active_instance,
            bg=T["danger_soft"], fg=T["danger_txt"], hover_bg="#541E2D",
            border="#7F1D1D", padx=10, pady=3
        ).pack(side="left")

        # 存档名称行
        r_name = tk.Frame(left, bg=T["surface"])
        r_name.pack(fill="x", pady=s(4))
        tk.Label(r_name, text="存档名称", bg=T["surface"], fg=T["text_dim"], font=("Microsoft YaHei UI", 9), width=9, anchor="w").pack(side="left")
        self._make_entry(r_name, self.instance_name_var).pack(side="left", fill="x", expand=True, padx=(0, s(6)), ipady=s(4))
        tk.Label(r_name, text="留空按版本名", bg=T["surface"], fg=T["text_muted"], font=("Microsoft YaHei UI", 8)).pack(side="left")

        # 版本行
        r1 = tk.Frame(left, bg=T["surface"])
        r1.pack(fill="x", pady=s(4))
        tk.Label(r1, text="MC 版本", bg=T["surface"], fg=T["text_dim"], font=("Microsoft YaHei UI", 9), width=9, anchor="w").pack(side="left")
        self.version_combo = ttk.Combobox(r1, textvariable=self.selected_version, width=13, state="readonly", style="Dark.TCombobox")
        self.version_combo.pack(side="left", fill="x", expand=True, padx=(0, s(6)))
        self._make_btn(r1, "刷新列表", self.load_versions_async, border=T["border_hi"], padx=10, pady=3).pack(side="left")
        tk.Checkbutton(
            r1, text="含快照", variable=self.show_snapshots, command=self._apply_version_filter,
            bg=T["surface"], fg=T["text_dim"], selectcolor=T["surface_alt"],
            activebackground=T["surface"], activeforeground=T["text"], font=("Microsoft YaHei UI", 9),
        ).pack(side="left", padx=(s(6), 0))

        # 内存与端口
        r2 = tk.Frame(left, bg=T["surface"])
        r2.pack(fill="x", pady=s(4))
        tk.Label(r2, text="分配内存", bg=T["surface"], fg=T["text_dim"], font=("Microsoft YaHei UI", 9), width=9, anchor="w").pack(side="left")
        ttk.Combobox(r2, textvariable=self.mem_var, values=["2", "4", "6", "8", "12"], width=5, state="readonly", style="Dark.TCombobox").pack(side="left")
        tk.Label(r2, text=" GB", bg=T["surface"], fg=T["text_dim"], font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(0, s(18)))
        tk.Label(r2, text="端口：", bg=T["surface"], fg=T["text_dim"], font=("Microsoft YaHei UI", 9)).pack(side="left")
        self._make_entry(r2, self.port_var, width=8, font_family="Consolas").pack(side="left", ipady=s(4))

        # 选项
        r3 = tk.Frame(left, bg=T["surface"])
        r3.pack(fill="x", pady=s(5))
        tk.Checkbutton(
            r3, text="允许离线玩家进服（关闭正版验证）", variable=self.offline_mode_var,
            bg=T["surface"], fg=T["text"], selectcolor=T["surface_alt"],
            activebackground=T["surface"], activeforeground=T["text"], font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", pady=s(1))
        tk.Checkbutton(
            r3, text="自动同意 Minecraft EULA 协议", variable=self.eula_var,
            bg=T["surface"], fg=T["text"], selectcolor=T["surface_alt"],
            activebackground=T["surface"], activeforeground=T["text"], font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", pady=s(1))

        # 目录行
        r4 = tk.Frame(left, bg=T["surface"])
        r4.pack(fill="x", pady=s(4))
        tk.Label(r4, text="存放位置", bg=T["surface"], fg=T["text_dim"], font=("Microsoft YaHei UI", 9), width=9, anchor="w").pack(side="left")
        self._make_entry(r4, self.server_root_var, font_size=8).pack(side="left", fill="x", expand=True, padx=(0, s(6)), ipady=s(4))
        self._make_btn(r4, "浏览", self._choose_root_dir, border=T["border_hi"], padx=10, pady=3).pack(side="left")

        # 手动兜底 & 自动扫描
        r5 = tk.Frame(left, bg=T["surface"])
        r5.pack(fill="x", pady=(s(6), 0))
        tk.Label(r5, text="本地工具", bg=T["surface"], fg=T["text_muted"], font=("Microsoft YaHei UI", 8), width=9, anchor="w").pack(side="left")
        self._make_btn(r5, "选 server.jar", self._choose_local_jar, bg=T["surface_alt"], fg=T["text_dim"], border=T["border"], font_size=8, padx=8, pady=2).pack(side="left", padx=(0, s(6)))
        self._make_btn(r5, "选 java.exe", self._choose_local_java, bg=T["surface_alt"], fg=T["text_dim"], border=T["border"], font_size=8, padx=8, pady=2).pack(side="left", padx=(0, s(6)))
        self._make_btn(r5, "自动扫描存档/核心", self.auto_scan_dialog, bg=T["blue_bg"], fg="#7DD3FC", hover_bg="#1E3A8A", border="#1E40AF", font_size=8, bold=True, padx=9, pady=2).pack(side="left")
        self.manual_label = tk.Label(left, text="", bg=T["surface"], fg=T["accent"], font=("Microsoft YaHei UI", 8), anchor="w")
        self.manual_label.pack(fill="x", pady=(s(3), 0))

        # ---------- 右卡片：02 / Radmin VPN 联机与权限 ----------
        right = tk.Frame(
            top_row, bg=T["surface"], padx=s(16), pady=s(14),
            highlightthickness=1, highlightbackground=T["border"],
        )
        right.grid(row=0, column=1, sticky="nsew", padx=(s(9), 0))

        rh = tk.Frame(right, bg=T["surface"])
        rh.pack(fill="x", pady=(0, s(10)))
        tk.Label(rh, text="02  Radmin VPN 联机与权限", bg=T["surface"], fg=T["text"], font=("Microsoft YaHei UI", 11, "bold")).pack(side="left")
        tk.Label(rh, text="异地免租服直连", bg=T["surface"], fg=T["accent"], font=("Microsoft YaHei UI", 8)).pack(side="right")

        self.radmin_status_label = tk.Label(
            right, text="正在检测 Radmin VPN ...", bg=T["surface"], fg=T["text_dim"],
            font=("Microsoft YaHei UI", 9, "bold"), anchor="w",
        )
        self.radmin_status_label.pack(fill="x", pady=(0, s(6)))

        addr_frame = tk.Frame(
            right, bg=T["console_bg"], padx=s(12), pady=s(10),
            highlightthickness=1, highlightbackground=T["border_hi"],
        )
        addr_frame.pack(fill="x", pady=(0, s(8)))
        self.addr_text = tk.Label(
            addr_frame, text="等待检测联机地址...", bg=T["console_bg"], fg="#34D399",
            font=("Consolas", 13, "bold"), anchor="w",
        )
        self.addr_text.pack(side="left", fill="x", expand=True)
        self._make_btn(
            addr_frame, "复制地址", self.copy_address,
            bg=T["accent"], fg="#052E16", hover_bg="#34D399",
            bold=True, padx=12, pady=4
        ).pack(side="right")

        net_btns = tk.Frame(right, bg=T["surface"])
        net_btns.pack(fill="x", pady=s(4))
        self._make_btn(net_btns, "刷新检测", self.refresh_network_status, border=T["border_hi"], padx=9, pady=4).pack(side="left", padx=(0, s(6)))
        self._make_btn(
            net_btns, "一键放行防火墙", self.allow_firewall,
            bg=T["blue_bg"], fg="#93C5FD", hover_bg="#1E3A8A", border="#1E40AF", padx=10, pady=4
        ).pack(side="left", padx=(0, s(6)))
        self._make_btn(net_btns, "Radmin 教程", self.show_radmin_guide, border=T["border_hi"], padx=9, pady=4).pack(side="left", padx=(0, s(6)))
        self._make_btn(net_btns, "安装/下载 Radmin", self.open_or_download_radmin, border=T["border_hi"], padx=9, pady=4).pack(side="left")

        self.fw_status_label = tk.Label(
            right, text="防火墙状态：检测中...", bg=T["surface"], fg=T["text_dim"],
            font=("Microsoft YaHei UI", 8), anchor="w", wraplength=s(460), justify="left",
        )
        self.fw_status_label.pack(fill="x", pady=(s(6), s(12)))

        tk.Frame(right, bg=T["border"], height=1).pack(fill="x", pady=(0, s(10)))

        # 在线玩家 & 管理员 OP 控制
        op_title = tk.Label(right, text="在线玩家与管理员控制", bg=T["surface"], fg=T["text_dim"], font=("Microsoft YaHei UI", 8, "bold"), anchor="w")
        op_title.pack(fill="x", pady=(0, s(4)))

        op_row = tk.Frame(right, bg=T["surface"])
        op_row.pack(fill="x")
        self.op_combo = ttk.Combobox(op_row, textvariable=self.op_name_var, width=12, font=("Microsoft YaHei UI", 9), style="Dark.TCombobox")
        self.op_combo.pack(side="left", fill="x", expand=True, padx=(0, s(6)))
        self._make_btn(op_row, "刷新", self.refresh_online_players, border=T["border_hi"], padx=8, pady=3).pack(side="left", padx=(0, s(5)))
        self._make_btn(
            op_row, "设为 OP", self.make_op,
            bg=T["amber_soft"], fg=T["amber_txt"], hover_bg="#453314", border="#92400E", bold=True, padx=10, pady=3
        ).pack(side="left", padx=(0, s(5)))
        self._make_btn(
            op_row, "取消 OP", self.remove_op,
            bg=T["danger_soft"], fg=T["danger_txt"], hover_bg="#541E2D", border="#7F1D1D", padx=10, pady=3
        ).pack(side="left", padx=(0, s(5)))
        self._make_btn(op_row, "备份存档", self.backup_world, border=T["border_hi"], padx=10, pady=3).pack(side="left")

        # ---------- 主操作栏 ----------
        action_bar = tk.Frame(body, bg=T["bg"])
        action_bar.pack(fill="x", pady=(s(14), s(8)))

        self.start_btn = self._make_btn(
            action_bar, "▶  一键下载并启动服务器", self.start_clicked,
            bg=T["accent"], fg="#052E16", hover_bg="#34D399",
            font_size=11, bold=True, padx=22, pady=9
        )
        self.start_btn.pack(side="left", padx=(0, s(10)))

        self.stop_btn = self._make_btn(
            action_bar, "■  安全关服 (stop)", self.stop_server,
            bg=T["danger"], fg="#FFFFFF", hover_bg=T["danger_hov"],
            font_size=10, bold=True, padx=18, pady=9, state="disabled"
        )
        self.stop_btn.pack(side="left", padx=(0, s(10)))

        self._make_btn(
            action_bar, "打开服务器目录", self.open_server_dir,
            bg=T["surface"], fg=T["text"], hover_bg=T["surface_hi"],
            border=T["border_hi"], padx=14, pady=9
        ).pack(side="left", padx=(0, s(8)))

        self._make_btn(
            action_bar, "导出排错报告", self.export_diagnostic_report,
            bg=T["surface"], fg=T["text_dim"], hover_bg=T["surface_hi"],
            border=T["border_hi"], padx=14, pady=9
        ).pack(side="left")

        # 进度条
        prog_frame = tk.Frame(body, bg=T["bg"])
        prog_frame.pack(fill="x", pady=(s(2), s(8)))
        self.progress_bar = ttk.Progressbar(prog_frame, mode="determinate", maximum=100, style="Dark.Horizontal.TProgressbar")
        self.progress_bar.pack(side="left", fill="x", expand=True, padx=(0, s(12)))
        self.progress_text = tk.Label(prog_frame, text="就绪", bg=T["bg"], fg=T["text_dim"], font=("Microsoft YaHei UI", 9), width=28, anchor="e")
        self.progress_text.pack(side="right")

        # ---------- 控制台日志与指令输入 ----------
        log_box = tk.Frame(
            body, bg=T["console_bg"],
            highlightthickness=1, highlightbackground=T["border"],
        )
        log_box.pack(fill="both", expand=True)

        log_hdr = tk.Frame(log_box, bg=T["surface_alt"], padx=s(12), pady=s(5))
        log_hdr.pack(side="top", fill="x")
        tk.Label(log_hdr, text="控制台日志", bg=T["surface_alt"], fg=T["text"], font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
        tk.Label(log_hdr, text="  ·  绿=成功  蓝=提示/测速  黄=警告  红=错误", bg=T["surface_alt"], fg=T["text_muted"], font=("Microsoft YaHei UI", 8)).pack(side="left")

        # 底部指令栏固定
        cmd_container = tk.Frame(log_box, bg=T["surface_alt"])
        cmd_container.pack(side="bottom", fill="x")
        tk.Frame(cmd_container, bg=T["border"], height=1).pack(side="top", fill="x")

        self.cmd_hint_label = tk.Label(
            cmd_container,
            text="提示：支持 / 开头，鼠标点击浮窗候选（带中文说明）或按 Tab 自动补全，↑/↓ 翻历史",
            bg=T["surface_alt"], fg=T["text_muted"], font=("Microsoft YaHei UI", 8),
            anchor="w", padx=s(12), pady=s(3),
        )
        self.cmd_hint_label.pack(side="top", fill="x")

        cmd_bar = tk.Frame(cmd_container, bg=T["surface_alt"], padx=s(10), pady=s(7))
        cmd_bar.pack(side="bottom", fill="x")
        tk.Label(
            cmd_bar, text="指令 >", bg=T["surface_alt"], fg=T["blue"],
            font=("Consolas", 10, "bold"),
        ).pack(side="left", padx=(s(2), s(8)))
        self.cmd_entry = self._make_entry(cmd_bar, self.cmd_var, font_family="Consolas", font_size=10)
        self.cmd_entry.configure(bg=T["console_bg"])
        self.cmd_entry.pack(side="left", fill="x", expand=True, padx=(0, s(8)), ipady=s(5))
        self.cmd_entry.bind("<Return>", lambda _e: self.send_command())
        self.cmd_entry.bind("<Tab>", self.on_cmd_tab)
        self.cmd_entry.bind("<Up>", lambda e: self.on_cmd_history(-1))
        self.cmd_entry.bind("<Down>", lambda e: self.on_cmd_history(1))
        self.cmd_entry.bind("<Escape>", lambda _e: self._hide_cmd_popup())
        self.cmd_entry.bind("<KeyRelease>", self.on_cmd_keyrelease)
        self._make_btn(
            cmd_bar, "发送指令", self.send_command,
            bg=T["blue_btn"], fg="#FFFFFF", hover_bg=T["blue_hov"],
            bold=True, padx=16, pady=5
        ).pack(side="right")

        text_wrap = tk.Frame(log_box, bg=T["console_bg"])
        text_wrap.pack(side="top", fill="both", expand=True, padx=s(6), pady=s(4))
        self.log_widget = tk.Text(
            text_wrap,
            bg=T["console_bg"],
            fg="#CBD5E1",
            insertbackground="#FFFFFF",
            font=("Consolas", 9),
            wrap="word",
            relief="flat",
            bd=0,
            padx=s(6),
            pady=s(4),
            state="disabled",
        )
        # 彩色日志语义标签
        self.log_widget.tag_configure("ok", foreground="#34D399")
        self.log_widget.tag_configure("info", foreground="#38BDF8")
        self.log_widget.tag_configure("warn", foreground="#FBBF24")
        self.log_widget.tag_configure("err", foreground="#F87171")
        self.log_widget.tag_configure("cmd", foreground="#C4B5FD")
        self.log_widget.tag_configure("dim", foreground="#94A3B8")

        scroll = ttk.Scrollbar(text_wrap, orient="vertical", command=self.log_widget.yview, style="Dark.Vertical.TScrollbar")
        self.log_widget.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_widget.pack(side="left", fill="both", expand=True)

    # ---------------- 多存档实例管理 ----------------
    def _suggest_free_port(self) -> int:
        used: set[int] = set()
        for meta in self.instance_metas.values():
            try:
                used.add(int(meta.get("port", 25565)))
            except Exception:
                pass
        for st in self.instances.values():
            meta = self.instance_metas.get(st.key, {})
            if st.is_running() and meta.get("port"):
                used.add(int(meta["port"]))
        p = 25565
        while p in used and p < 26000:
            p += 1
        return p

    def _display_label_for(self, key: str) -> str:
        meta = self.instance_metas.get(key, {})
        name = meta.get("name", key)
        st = self.instances.get(key)
        dot = "🟢 " if (st and st.is_running()) else ""
        ver = meta.get("version") or ""
        port = meta.get("port") or 25565
        return f"{dot}{name} ({ver or '自定义'} | :{port})"

    def _refresh_instance_combo(self) -> None:
        labels = [self._display_label_for(k) for k in self.instance_metas.keys()]
        self.instance_combo["values"] = labels
        if self.active_key in self.instance_metas:
            self.instance_pick_var.set(self._display_label_for(self.active_key))
        elif labels:
            self.instance_pick_var.set("")

    def _reload_instances(self, select_first: bool = False) -> None:
        server_root = Path(self.server_root_var.get().strip())
        found = scan_instances(server_root)
        self.instance_metas = {}
        for meta in found:
            key = meta["folder"]
            self.instance_metas[key] = meta
            self._get_or_create_state(key, meta["path"])

        self._refresh_instance_combo()
        if select_first and found:
            first_key = found[0]["folder"]
            self._switch_to_instance(first_key)
        elif not found:
            self.active_key = ""
            self._update_active_ui_state()

    def _on_select_instance(self) -> None:
        sel = self.instance_pick_var.get()
        for key in self.instance_metas.keys():
            if self._display_label_for(key) == sel:
                self._switch_to_instance(key)
                return

    def _switch_to_instance(self, key: str) -> None:
        meta = self.instance_metas.get(key)
        if not meta:
            return
        self.active_key = key
        self.instance_name_var.set(meta.get("name", key))
        if meta.get("version"):
            self.selected_version.set(meta["version"])
        self.mem_var.set(str(meta.get("mem_gb", 4)))
        self.port_var.set(str(meta.get("port", 25565)))
        self.offline_mode_var.set(bool(meta.get("offline_mode", True)))
        self.custom_jar_path.set("")
        self.manual_label.configure(text="")

        self._refresh_instance_combo()
        self._redraw_active_logs()
        self._update_active_ui_state()
        self.refresh_network_status()

    def new_instance(self) -> None:
        # 切换为新建草稿状态，不覆盖已有运行中的服务器
        self.active_key = ""
        self.instance_pick_var.set("（新建中 - 启动后自动保存）")
        ver = self.selected_version.get().strip() or "server"
        base_idx = len(self.instance_metas) + 1
        self.instance_name_var.set(f"{ver}_存档{base_idx}")
        self.port_var.set(str(self._suggest_free_port()))
        self.custom_jar_path.set("")
        self.manual_label.configure(text="")
        self._redraw_active_logs()
        self._update_active_ui_state()
        self.log(f"已切换到新建存档草稿，请确认版本/名称/端口（建议端口 {self.port_var.get()}），点【一键下载并启动服务器】即可创建。")

    def delete_active_instance(self) -> None:
        key = self.active_key
        if not key or key not in self.instance_metas:
            messagebox.showinfo("提示", "请先在「我的存档」下拉框里选中一个已保存的存档。")
            return
        st = self.instances.get(key)
        if st and st.is_running():
            messagebox.showwarning("无法删除", f"存档「{key}」正在运行中！\n请先点【安全关服 (stop)】后再删除。")
            return

        meta = self.instance_metas[key]
        server_root = Path(self.server_root_var.get().strip()).resolve()
        target_dir = Path(meta["path"]).resolve()
        # 安全边界校验：只允许删除 servers 目录下的直接子文件夹
        if target_dir.parent != server_root or not target_dir.exists():
            messagebox.showerror("安全拦截", f"目标路径异常，已取消删除：\n{target_dir}")
            return

        display_name = meta.get("name", key)
        ok = messagebox.askyesno(
            "确认删除存档",
            f"确定要永久删除以下存档吗？\n\n"
            f"• 存档名：{display_name}\n"
            f"• 文件夹：{target_dir}\n\n"
            "删除后无法恢复（建议重要存档先点【备份存档】）！",
            icon="warning",
        )
        if not ok:
            return

        try:
            shutil.rmtree(target_dir)
            self.instances.pop(key, None)
            self.instance_metas.pop(key, None)
            self.active_key = ""
            self._reload_instances(select_first=True)
            self.log(f"已删除存档：{display_name}（{target_dir.name}）")
        except Exception as e:
            messagebox.showerror("删除失败", f"未能删除存档文件夹：\n{e}")

    def _log_tag_for(self, line: str) -> str:
        low = line.lower()
        if any(k in line for k in ("[成功]", "开服成功", "备份完成", "加载成功", "[完成]", "已补全", "已填入")) or "Done (" in line:
            return "ok"
        if any(k in line for k in ("[错误]", "ERROR", "Exception", "FAILED")) or "traceback" in low:
            return "err"
        if any(k in line for k in ("WARN", "[提醒]", "尚未", "未打开", "未检测", "冲突", "持续过慢")):
            return "warn"
        if any(k in line for k in ("[提示]", "[中文提示]", "[测速]", "[择优]", "[下载", "[本机]", "[联机]", "[内网]", "[关服]")):
            return "info"
        if re.match(r"^(?:\[\d\d:\d\d:\d\d\]\s*)?>\s", line):
            return "cmd"
        if line.startswith("===="):
            return "dim"
        return ""

    def _insert_colored_log(self, line: str) -> None:
        tag = self._log_tag_for(line)
        if tag:
            self.log_widget.insert("end", line + "\n", tag)
        else:
            self.log_widget.insert("end", line + "\n")

    def _redraw_active_logs(self) -> None:
        self.log_widget.configure(state="normal")
        self.log_widget.delete("1.0", "end")
        st = self.instances.get(self.active_key)
        if st and st.log_lines:
            for ln in st.log_lines:
                self._insert_colored_log(ln)
            self.log_widget.see("end")
        self.log_widget.configure(state="disabled")

    def _update_active_ui_state(self) -> None:
        st = self.instances.get(self.active_key)
        running = bool(st and st.is_running())
        if running:
            self.status_badge.configure(
                text=f"● 运行中  {st.key}", bg="#064E3B", fg="#6EE7B7",
                highlightbackground="#10B981",
            )
            self.start_btn.configure(state="disabled", bg=THEME["surface_hi"], fg="#64748B")
            self.stop_btn.configure(state="normal", bg=THEME["danger"], fg="#FFFFFF")
            players = sorted(st.online_players)
        else:
            run_cnt = sum(1 for s_ in self.instances.values() if s_.is_running())
            if run_cnt > 0:
                self.status_badge.configure(
                    text=f"● 待机（后台 {run_cnt} 个服运行中）", bg="#172554", fg="#93C5FD",
                    highlightbackground="#2563EB",
                )
            else:
                self.status_badge.configure(
                    text="● 未运行", bg=THEME["surface_hi"], fg=THEME["text_dim"],
                    highlightbackground=THEME["border_hi"],
                )
            self.start_btn.configure(state="normal", bg=THEME["accent"], fg="#052E16")
            self.stop_btn.configure(state="disabled", bg=THEME["surface_hi"], fg="#64748B")
            players = []
        self.op_combo["values"] = players
        if players and self.op_name_var.get().strip() not in players:
            self.op_name_var.set(players[0])

    # ---------------- 线程安全 UI 更新 ----------------
    def log(self, msg: str, key: str | None = None) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        target_key = key if key is not None else self.active_key
        st = self.instances.get(target_key)
        if st:
            st.append_log(line)
        self.msg_queue.put(("log", (target_key, line)))

    def log_raw(self, line: str, key: str) -> None:
        clean = line.rstrip("\r\n")
        st = self.instances.get(key)
        if st:
            st.append_log(clean)
        self.msg_queue.put(("log", (key, clean)))
        self._inspect_online_players(clean, key)
        self._inspect_friendly_tips(clean, key)
        self._inspect_server_error(clean, key)

    def set_progress(self, pct: float, text: str) -> None:
        self.msg_queue.put(("progress", (pct, text)))

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.msg_queue.get_nowait()
                if kind == "log":
                    target_key, line = payload
                    if target_key == self.active_key or target_key == "":
                        self.log_widget.configure(state="normal")
                        self._insert_colored_log(line)
                        self.log_widget.see("end")
                        self.log_widget.configure(state="disabled")
                elif kind == "progress":
                    pct, text = payload
                    self.progress_bar["value"] = pct
                    self.progress_text.configure(text=text)
                elif kind == "versions_loaded":
                    self._apply_version_filter()
                elif kind == "server_state":
                    self._refresh_instance_combo()
                    self._update_active_ui_state()
                elif kind == "network":
                    radmin_ip, cached_radmin_ip, lan_ip, fw_ok = payload
                    self.radmin_ip = radmin_ip
                    self.cached_radmin_ip = cached_radmin_ip
                    self.lan_ip = lan_ip
                    port = self._get_port()
                    if radmin_ip:
                        self.radmin_status_label.configure(text="● Radmin VPN 已运行（请确认已开机进房）", fg="#34D399")
                        self.addr_text.configure(text=f"{radmin_ip}:{port}", fg="#34D399")
                    elif cached_radmin_ip:
                        self.radmin_status_label.configure(text="○ Radmin VPN 未打开（仅检测到历史网卡 IP）", fg="#FBBF24")
                        self.addr_text.configure(text=f"{(lan_ip or '127.0.0.1')}:{port}", fg="#FCD34D")
                    elif lan_ip:
                        self.radmin_status_label.configure(text="○ 未检测到 Radmin VPN（当前为局域网）", fg="#FBBF24")
                        self.addr_text.configure(text=f"{lan_ip}:{port}", fg="#FCD34D")
                    else:
                        self.radmin_status_label.configure(text="○ 未检测到 Radmin VPN", fg="#F87171")
                        self.addr_text.configure(text=f"127.0.0.1:{port}", fg="#CBD5E1")
                    if fw_ok:
                        self.fw_status_label.configure(text=f"防火墙状态：TCP {port} 已放行", fg="#34D399")
                    else:
                        self.fw_status_label.configure(
                            text=f"防火墙状态：TCP {port} 尚未放行（建议点上方「一键放行防火墙」）",
                            fg="#FBBF24",
                        )
                elif kind == "online_players":
                    target_key, players = payload
                    if target_key == self.active_key:
                        self.op_combo["values"] = players
                        cur = self.op_name_var.get().strip()
                        if players and (not cur or cur not in players):
                            self.op_name_var.set(players[0])
                elif kind == "tip":
                    title, body = payload
                    messagebox.showwarning(title, body)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _get_port(self) -> int:
        try:
            p = int(self.port_var.get().strip())
            if 1 <= p <= 65535:
                return p
        except Exception:
            pass
        return 25565

    def _get_mem_gb(self) -> int:
        try:
            m = int(self.mem_var.get().strip())
            return max(1, min(m, 64))
        except Exception:
            return 4

    # ---------------- 版本与网络 ----------------
    def load_versions_async(self) -> None:
        self.loading_versions = True
        self.log("正在拉取 MC 原版版本列表（优先国内 BMCLAPI 镜像）...")

        def worker():
            last_err = None
            try:
                for url, name in [(BMCLAPI_MANIFEST, "BMCLAPI 国内镜像"), (MOJANG_MANIFEST, "Mojang 官方源")]:
                    try:
                        data = http_get_json(url, timeout=12)
                        versions = data.get("versions", []) if isinstance(data, dict) else []
                        if versions:
                            self.manifest_versions = versions
                            self.version_map = {v["id"]: v for v in versions}
                            self.log(f"版本列表加载成功（{name}，共 {len(versions)} 个版本）")
                            self.msg_queue.put(("versions_loaded", None))
                            return
                    except Exception as e:
                        last_err = e
                        err_text = str(e)
                        if "Unterminated string" in err_text or "Expecting" in err_text or "JSON" in err_text:
                            self.log(f"[提示] {name}响应不完整，正在自动切换备用源...")
                        elif "timed out" in err_text.lower():
                            self.log(f"[提示] {name}连接超时，正在自动切换备用源...")
                        else:
                            self.log(f"[提示] {name}拉取失败，正在自动切换备用源...")
                self.log(f"[错误] 无法拉取版本列表：{last_err}。你仍可通过「选本地 server.jar」或已有存档直接开服。")
            finally:
                self.loading_versions = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply_version_filter(self) -> None:
        include_snap = self.show_snapshots.get()
        ids = [
            v["id"]
            for v in self.manifest_versions
            if include_snap or v.get("type") == "release"
        ]
        self.version_combo["values"] = ids
        if ids and self.selected_version.get() not in ids:
            self.selected_version.set(ids[0])

    def refresh_network_status(self) -> None:
        port = self._get_port()

        def worker():
            radmin_ip, cached_radmin_ip, lan_ip = detect_radmin_and_lan_ips()
            fw_ok = check_firewall_rule(port)
            self.msg_queue.put(("network", (radmin_ip, cached_radmin_ip, lan_ip, fw_ok)))

        threading.Thread(target=worker, daemon=True).start()

    def copy_address(self) -> None:
        addr = self.addr_text.cget("text")
        if "等待" in addr:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(addr)
        self.log(f"已复制联机地址：{addr}（直接发给 Radmin 同房间朋友即可）")

    def allow_firewall(self) -> None:
        port = self._get_port()
        ok = messagebox.askyesno(
            "放行 Windows 防火墙",
            f"即将向 Windows 防火墙添加入站允许规则（TCP {port}），\n"
            "点击“是”后系统会弹出管理员授权窗口，请点“是”同意。",
        )
        if not ok:
            return

        def worker():
            try:
                add_firewall_rule_elevated(port)
                self.log(f"已尝试放行防火墙端口 TCP {port}")
            except Exception as e:
                self.log(f"[提示] 防火墙放行未完成：{e}")
            self.refresh_network_status()

        threading.Thread(target=worker, daemon=True).start()

    def open_or_download_radmin(self) -> None:
        installers = sorted(self.base_dir.glob("Radmin_VPN*.exe"), reverse=True)
        if installers:
            target = installers[0]
            self.log(f"检测到本地官方安装包，正在启动：{target.name}")
            try:
                os.startfile(str(target))
                return
            except Exception as e:
                self.log(f"[提示] 启动本地安装包失败，改为打开官网：{e}")
        self.log("同目录未找到 Radmin_VPN*.exe，正在打开官网...")
        webbrowser.open(RADMIN_URL)

    def show_radmin_guide(self) -> None:
        messagebox.showinfo(
            "Radmin VPN 3 步多人联机教程",
            "1. 房主和朋友都安装 Radmin VPN（免费、免注册）\n"
            "2. 房主点【网络 → 创建网络】设房间名和密码；\n"
            "   朋友点【网络 → 加入网络】输入同一房间名和密码\n"
            "3. 本软件检测到 26.x.x.x 地址后点【复制地址】，\n"
            "   朋友打开 MC 多人游戏直接添加/直连即可！\n\n"
            "小提示：如果朋友进不来，请点本软件的【一键放行防火墙】。",
        )

    def _choose_root_dir(self) -> None:
        d = filedialog.askdirectory(initialdir=self.server_root_var.get())
        if d:
            data_dir, server_root = normalize_data_and_server_root(Path(d))
            self.data_dir = data_dir
            self.server_root_var.set(str(server_root))
            self.runtime_root = self.data_dir / "runtime"
            self.user_cfg["data_dir"] = str(self.data_dir)
            save_user_config(self.user_cfg)
            self._reload_instances(select_first=True)
            self.log(f"已更新并记住存档目录：{server_root}")

    def _choose_local_jar(self) -> None:
        f = filedialog.askopenfilename(filetypes=[("JAR 文件", "*.jar"), ("所有文件", "*.*")])
        if f:
            if ".minecraft" in f.lower() and "versions" in f.lower():
                ok = messagebox.askyesno(
                    "注意：可能是客户端核心",
                    "你选的像是 HMCL/PCL 下载的游戏客户端 jar，不是开服用的 server.jar，\n"
                    "用客户端 jar 开服通常会报错！\n\n确定仍要使用它吗？",
                )
                if not ok:
                    return
            self.custom_jar_path.set(f)
            self.manual_label.configure(text=f"已选JAR:{Path(f).name}")
            self.log(f"已指定本地服务端核心：{f}")

    def auto_scan_dialog(self) -> None:
        self.log("正在自动扫描电脑常见位置上的 MC 服务端存档与 server.jar 核心...")

        def worker():
            roots, jars = auto_scan_mc_assets([self.base_dir, self.data_dir, Path(self.server_root_var.get().strip())])
            self.root.after(0, lambda: self._show_scan_results(roots, jars))

        threading.Thread(target=worker, daemon=True).start()

    def _show_scan_results(self, roots: list[Path], jars: list[Path]) -> None:
        if not roots and not jars:
            messagebox.showinfo(
                "扫描完成",
                "未在常见位置（软件目录、桌面、下载、文档、D盘浅层）发现已有服务端存档或 server.jar。\n\n"
                "如果是首次开服，直接选好 MC 版本点【一键下载并启动服务器】即可！",
            )
            return

        dlg = tk.Toplevel(self.root)
        dlg.title("自动扫描结果 - 导入存档或核心")
        dlg.configure(bg=THEME["surface"])
        s = self.S
        w, h = s(700), s(470)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        dlg.geometry(f"{w}x{h}+{(sw - w)//2}+{(sh - h)//2}")

        tk.Label(
            dlg,
            text=f"扫描到 {len(roots)} 个存档目录、{len(jars)} 个 server.jar 服务端核心",
            bg=THEME["surface"],
            fg=THEME["text"],
            font=("Microsoft YaHei UI", 11, "bold"),
            anchor="w",
        ).pack(fill="x", padx=s(18), pady=(s(16), s(10)))

        tk.Label(dlg, text="发现的存档根目录（选中后点加载）：", bg=THEME["surface"], fg=THEME["text_dim"], font=("Microsoft YaHei UI", 9), anchor="w").pack(fill="x", padx=s(18))
        root_lb = tk.Listbox(
            dlg, height=6, font=("Consolas", 9), selectmode="single",
            bg=THEME["console_bg"], fg=THEME["text"], selectbackground=THEME["blue_btn"],
            selectforeground="#FFFFFF", relief="flat", highlightthickness=1, highlightbackground=THEME["border"],
        )
        root_lb.pack(fill="x", padx=s(18), pady=(s(4), s(8)))
        for p in roots:
            root_lb.insert("end", str(p))
        if roots:
            root_lb.selection_set(0)

        def use_selected_root():
            sel = root_lb.curselection()
            if not sel:
                return
            picked = roots[sel[0]]
            data_dir, server_root = normalize_data_and_server_root(picked)
            self.data_dir = data_dir
            self.server_root_var.set(str(server_root))
            self.runtime_root = self.data_dir / "runtime"
            self.user_cfg["data_dir"] = str(self.data_dir)
            save_user_config(self.user_cfg)
            self._reload_instances(select_first=True)
            self.log(f"已导入并切换到扫描到的存档目录：{server_root}")
            dlg.destroy()

        self._make_btn(
            dlg, "加载选中存档目录", use_selected_root,
            bg=THEME["accent"], fg="#052E16", hover_bg="#34D399", bold=True, padx=14, pady=5
        ).pack(anchor="w", padx=s(18), pady=(0, s(14)))

        tk.Label(dlg, text="发现的服务端核心 server.jar（已自动排除客户端 jar）：", bg=THEME["surface"], fg=THEME["text_dim"], font=("Microsoft YaHei UI", 9), anchor="w").pack(fill="x", padx=s(18))
        jar_lb = tk.Listbox(
            dlg, height=6, font=("Consolas", 9), selectmode="single",
            bg=THEME["console_bg"], fg=THEME["text"], selectbackground=THEME["blue_btn"],
            selectforeground="#FFFFFF", relief="flat", highlightthickness=1, highlightbackground=THEME["border"],
        )
        jar_lb.pack(fill="x", padx=s(18), pady=(s(4), s(8)))
        for p in jars:
            jar_lb.insert("end", str(p))
        if jars:
            jar_lb.selection_set(0)

        def use_selected_jar():
            sel = jar_lb.curselection()
            if not sel:
                return
            jp = jars[sel[0]]
            self.custom_jar_path.set(str(jp))
            self.manual_label.configure(text=f"已选JAR:{jp.name}")
            self.log(f"已选用扫描到的服务端核心：{jp}")
            dlg.destroy()

        self._make_btn(
            dlg, "选用选中 server.jar", use_selected_jar,
            bg=THEME["blue_btn"], fg="#FFFFFF", hover_bg=THEME["blue_hov"], bold=True, padx=14, pady=5
        ).pack(anchor="w", padx=s(18))

        dlg.grab_set()

    def _choose_local_java(self) -> None:
        f = filedialog.askopenfilename(filetypes=[("Java 可执行文件", "java.exe"), ("所有文件", "*.*")])
        if f:
            self.custom_java_path.set(f)
            ver = parse_java_major(Path(f))
            self.manual_label.configure(text=f"已选Java:{ver or '?'}")
            self.log(f"已指定本地 Java：{f}（版本：{ver or '未知'}）")

    # ---------------- 部署与启动 ----------------
    def start_clicked(self) -> None:
        ver_id = self.selected_version.get().strip()
        if not ver_id and not self.custom_jar_path.get():
            messagebox.showwarning("提示", "请先等待版本列表加载完成并选择一个 MC 版本，或手动选择本地 server.jar。")
            return

        port = self._get_port()
        mem_gb = self._get_mem_gb()
        offline_mode = self.offline_mode_var.get()
        agree_eula = self.eula_var.get()
        if not agree_eula:
            messagebox.showwarning("提示", "必须同意 Minecraft EULA 协议才能启动服务器。")
            return

        # 确定存档名称与目录
        raw_name = self.instance_name_var.get().strip()
        if not raw_name:
            raw_name = f"vanilla_{ver_id}" if ver_id else "vanilla_custom"
            self.instance_name_var.set(raw_name)
        folder_name = sanitize_instance_name(raw_name)
        server_dir = Path(self.server_root_var.get().strip()) / folder_name

        # 防止同端口冲突（如果已有其他正在运行的实例占用了同一端口）
        for other_key, other_st in self.instances.items():
            if other_key != folder_name and other_st.is_running():
                other_port = int(self.instance_metas.get(other_key, {}).get("port", 25565))
                if other_port == port:
                    messagebox.showwarning(
                        "端口冲突",
                        f"存档「{other_key}」正在使用端口 {port} 运行！\n"
                        f"请把当前存档端口改成 {self._suggest_free_port()} 再启动。",
                    )
                    return

        st = self._get_or_create_state(folder_name, server_dir)
        if st.is_running():
            messagebox.showinfo("提示", f"存档「{raw_name}」正在运行中。")
            return

        # 保存实例元数据并切换为当前激活实例
        # 如果本地还没有 server.jar 且版本清单还在拉取中，先友好提示稍候，不报吓人的“未找到版本”错误
        if not self.custom_jar_path.get() and not (server_dir / "server.jar").exists():
            if ver_id not in self.version_map and self.loading_versions:
                messagebox.showinfo(
                    "正在拉取版本列表",
                    "正在拉取版本镜像清单，尚未加载完成。\n请稍等 2～3 秒，等日志出现“版本列表加载成功”后再点启动！",
                )
                return

        meta = {
            "name": raw_name,
            "folder": folder_name,
            "version": ver_id,
            "mem_gb": mem_gb,
            "port": port,
            "offline_mode": offline_mode,
        }
        write_instance_meta(server_dir, meta)
        meta["path"] = server_dir
        self.instance_metas[folder_name] = meta
        self.active_key = folder_name
        st.alerted_errors.clear()
        st.online_players.clear()
        self.cancel_event.clear()
        self._refresh_instance_combo()
        self._redraw_active_logs()
        self._update_active_ui_state()

        self.start_btn.configure(state="disabled")
        threading.Thread(
            target=self._deploy_and_start_worker,
            args=(folder_name, ver_id, server_dir, port, mem_gb, offline_mode),
            daemon=True,
        ).start()

    def _deploy_and_start_worker(
        self, key: str, ver_id: str, server_dir: Path, port: int, mem_gb: int, offline_mode: bool
    ) -> None:
        st = self._get_or_create_state(key, server_dir)
        log_k = lambda m: self.log(m, key=key)
        try:
            server_dir.mkdir(parents=True, exist_ok=True)
            jar_path = server_dir / "server.jar"
            required_java = 21

            # 1) 准备 server.jar 和所需的 Java 主版本
            if self.custom_jar_path.get():
                src_jar = Path(self.custom_jar_path.get())
                if not src_jar.exists():
                    raise RuntimeError("手动选择的 server.jar 不存在")
                if src_jar.resolve() != jar_path.resolve():
                    shutil.copy2(src_jar, jar_path)
                log_k(f"已使用本地服务端核心：{src_jar.name}")
                if ver_id in self.version_map:
                    try:
                        vmeta = self._fetch_version_json(self.version_map[ver_id]["url"])
                        required_java = int(vmeta.get("javaVersion", {}).get("majorVersion", 21))
                    except Exception:
                        pass
            else:
                v_entry = self.version_map.get(ver_id)
                if not v_entry:
                    if jar_path.exists():
                        # 本地已存在该存档的 server.jar，版本清单未就绪时直接复用秒启动
                        log_k(f"版本清单尚未加载完成，已直接复用本地已有服务端核心：{jar_path.name}")
                        required_java = 21 if not ver_id.startswith("1.1") else 17
                        if ver_id.startswith(("1.12", "1.11", "1.10", "1.9", "1.8", "1.7")):
                            required_java = 8
                        elif ver_id.startswith(("1.20.5", "1.20.6", "1.21")):
                            required_java = 21
                        elif ver_id.startswith("26."):
                            required_java = 25
                    elif self.loading_versions:
                        self.log("[提示] 正在拉取版本镜像清单，尚未加载完成，请稍等几秒再点启动。", key=key)
                        self.set_progress(0.0, "正在拉取版本列表...")
                        self.msg_queue.put(("tip", ("正在拉取版本列表", "版本镜像清单还在拉取中，尚未加载出来，请稍等 2～3 秒后再点启动！")))
                        return
                    else:
                        raise RuntimeError(f"未在版本清单中找到 {ver_id}，请先点【刷新列表】重试，或使用已有本地 server.jar。")
                else:
                    log_k(f"正在获取 {ver_id} 版本详情...")
                    vmeta = self._fetch_version_json(v_entry["url"])
                    required_java = int(vmeta.get("javaVersion", {}).get("majorVersion", 21))
                    server_dl = vmeta.get("downloads", {}).get("server", {})
                    s_url = server_dl.get("url")
                    s_sha1 = server_dl.get("sha1")
                    if not s_url:
                        raise RuntimeError(f"该版本 ({ver_id}) 没有官方服务端下载信息")

                    need_dl_jar = True
                    if jar_path.exists() and s_sha1:
                        if sha1_of_file(jar_path).lower() == s_sha1.lower():
                            need_dl_jar = False
                            log_k(f"本地已存在完整 {ver_id} 的 server.jar，跳过下载。")

                    if need_dl_jar:
                        dl_urls = mirror_mojang_url(s_url)
                        log_k(f"开始下载 {ver_id} 原版服务端（需要 Java {required_java}）...")
                        download_file_with_fallback(
                            dl_urls,
                            jar_path,
                            self.set_progress,
                            log_k,
                            expected_sha1=s_sha1,
                            stop_flag=self.cancel_event,
                        )

            # 2) 准备 Java 环境
            java_exe: Path | None = None
            if self.custom_java_path.get():
                p = Path(self.custom_java_path.get())
                if p.exists():
                    java_exe = p
                    log_k(f"使用手动指定的 Java：{p}")
            else:
                found = find_local_javas(self.runtime_root)
                java_exe = pick_best_java(found, required_java)
                if java_exe:
                    jver = parse_java_major(java_exe)
                    log_k(f"已复用本机/便携 Java {jver}：{java_exe}")
                else:
                    log_k(f"未检测到匹配的 Java {required_java}，正在自动下载便携版 JRE...")
                    java_exe = self._download_portable_java(required_java, log_k)

            # 3) 写入 EULA、server.properties、备用 start_server.bat
            write_eula(server_dir)
            update_server_properties(server_dir / "server.properties", port=port, online_mode=not offline_mode)
            write_start_bat(server_dir, java_exe, "server.jar", mem_gb)
            log_k(
                f"已自动配置：eula=true | 端口={port} | "
                f"正版验证={'关闭（支持离线）' if offline_mode else '开启'}"
            )

            # 4) 检查防火墙并提示
            if not check_firewall_rule(port):
                log_k(f"[提醒] 检测到 Windows 防火墙尚未放行 TCP {port}，如果朋友连不上请点上方【一键放行防火墙】。")

            # 5) 启动 Java 服务端
            self.set_progress(100.0, f"正在启动 {key}...")
            cmd = [str(java_exe), f"-Xms1G", f"-Xmx{mem_gb}G", "-jar", "server.jar", "nogui"]
            log_k(f"启动命令：{' '.join(cmd)}")

            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            st.proc = subprocess.Popen(
                cmd,
                cwd=str(server_dir),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
            self.msg_queue.put(("server_state", None))
            self.refresh_network_status()

            assert st.proc.stdout is not None
            for line in st.proc.stdout:
                self.log_raw(line, key=key)

            rc = st.proc.wait()
            log_k(f"服务器已停止（退出码：{rc}）")
            self.set_progress(0.0, "已停止")
        except Exception as e:
            log_k(f"[错误] {e}")
            self.set_progress(0.0, "出错")
            self.msg_queue.put(("tip", ("部署/启动失败", str(e))))
        finally:
            st.proc = None
            st.online_players.clear()
            self.msg_queue.put(("online_players", (key, [])))
            self.msg_queue.put(("server_state", None))

    def _fetch_version_json(self, url: str) -> dict:
        last_err = None
        for u in mirror_mojang_url(url):
            try:
                return http_get_json(u, timeout=12)  # type: ignore[return-value]
            except Exception as e:
                last_err = e
        raise RuntimeError(f"获取版本详情失败：{last_err}")

    def _download_portable_java(self, required_major: int, log_cb=None) -> Path:
        logger = log_cb or self.log
        urls = resolve_java_download_urls(required_major, logger)
        if not urls:
            raise RuntimeError(
                f"未能获取 Java {required_major} 下载地址。\n"
                "请检查网络，或自行安装对应版本 Java 后点【选本地 java.exe】。"
            )
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        zip_path = self.runtime_root / f"jre_{required_major}_win_x64.zip"
        target_dir = self.runtime_root / f"jre-{required_major}"

        download_file_with_fallback(
            urls,
            zip_path,
            self.set_progress,
            logger,
            timeout=25,
            stop_flag=self.cancel_event,
        )
        logger(f"正在解压便携版 Java {required_major} ...")
        self.set_progress(95.0, f"正在解压 Java {required_major}...")
        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        target_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(target_dir)
        zip_path.unlink(missing_ok=True)

        exes = list(target_dir.rglob("bin/java.exe"))
        if not exes:
            raise RuntimeError("解压后的 Java 目录中未找到 bin/java.exe")
        logger(f"便携版 Java {required_major} 准备完成：{exes[0]}")
        return exes[0]

    def _inspect_online_players(self, line: str, key: str) -> None:
        st = self.instances.get(key)
        if not st:
            return
        # 1) 玩家加入: [INFO]: Steve joined the game
        m_join = re.search(r":\s+([A-Za-z0-9_]{1,32})\s+joined the game", line)
        if m_join:
            name = m_join.group(1)
            if name not in st.online_players:
                st.online_players.add(name)
                self.msg_queue.put(("online_players", (key, sorted(st.online_players))))
            return

        # 2) 玩家离开: [INFO]: Steve left the game
        m_left = re.search(r":\s+([A-Za-z0-9_]{1,32})\s+left the game", line)
        if m_left:
            name = m_left.group(1)
            if name in st.online_players:
                st.online_players.discard(name)
                self.msg_queue.put(("online_players", (key, sorted(st.online_players))))
            return

        # 3) list 指令回包: There are 2 of a max of 20 players online: Steve, Alex
        m_list = re.search(r"players online:\s*(.*)$", line, flags=re.I)
        if m_list:
            raw = m_list.group(1).strip()
            names = [n.strip() for n in raw.split(",") if re.match(r"^[A-Za-z0-9_]{1,32}$", n.strip())]
            st.online_players = set(names)
            self.msg_queue.put(("online_players", (key, sorted(st.online_players))))

    def refresh_online_players(self) -> None:
        if not self.server_proc or self.server_proc.poll() is not None or not self.server_proc.stdin:
            self.log("[提示] 服务器未运行，无法获取在线玩家。")
            return
        try:
            self.server_proc.stdin.write("list\n")
            self.server_proc.stdin.flush()
            self.log("> list（正在刷新在线玩家列表...）")
        except Exception as e:
            self.log(f"[错误] 刷新在线玩家失败：{e}")

    def _inspect_friendly_tips(self, line: str, key: str) -> None:
        st = self.instances.get(key)
        if not st:
            return
        # 1) 开服成功（区分 Radmin VPN 已连接 / 未连接）
        m_done = re.search(r"Done \(([^)]+)\)!", line)
        if m_done and "done_tip" not in st.alerted_errors:
            st.alerted_errors.add("done_tip")
            elapsed = m_done.group(1)
            port = int(self.instance_metas.get(key, {}).get("port", self._get_port()))
            self.log("====================================================", key=key)
            if self.radmin_ip:
                self.set_progress(100.0, f"开服成功（耗时 {elapsed}）")
                self.log(f"[成功] 开服成功！（耗时 {elapsed}）现在可以进游戏了！", key=key)
                self.log(f"[本机] 自己进服：多人游戏 -> 直接连接 -> 127.0.0.1:{port}", key=key)
                self.log(f"[联机] Radmin VPN 已连接！复制右上角地址发给朋友：{self.radmin_ip}:{port}", key=key)
            else:
                self.set_progress(100.0, f"开服成功（耗时 {elapsed}，Radmin 未连接）")
                self.log(f"[成功] 开服成功！（耗时 {elapsed}）目前仅本机/局域网可进！", key=key)
                self.log(f"[本机] 自己进服：多人游戏 -> 直接连接 -> 127.0.0.1:{port}", key=key)
                if self.lan_ip:
                    self.log(f"[内网] 同 Wi-Fi 的朋友可直连局域网地址：{self.lan_ip}:{port}", key=key)
                self.log("[提示] 检测到 Radmin VPN 尚未连接！异地朋友想联机，请先打开 Radmin VPN 建房间，", key=key)
                self.log("       再点右上角【刷新检测】获取 26.x.x.x 联机地址发给朋友。", key=key)
            self.log("[关服] 请点红色【安全关服 (stop)】，别直接叉窗口防炸档！", key=key)
            self.log("====================================================", key=key)
            return

        # 2) 离线模式黄字提示解释（避免小白以为报错）
        if "RUNNING IN OFFLINE/INSECURE MODE" in line and "offline_tip" not in st.alerted_errors:
            st.alerted_errors.add("offline_tip")
            self.log("[中文提示] 已按设置关闭正版验证，未买正版的朋友也能进服（正常运行，不是报错）", key=key)
            return

        # 3) 正在生成世界
        if "Preparing level" in line and "prep_tip" not in st.alerted_errors:
            st.alerted_errors.add("prep_tip")
            self.log("[中文提示] 正在加载/生成世界地图，首次开服会稍微久一点，请稍候...", key=key)
            return

        # 4) 玩家进出提示
        m_join = re.search(r":\s+([A-Za-z0-9_]{1,32})\s+joined the game", line)
        if m_join:
            self.log(f"[中文提示] 玩家 {m_join.group(1)} 已进入服务器（可在右上角下拉框一键设为 OP）", key=key)
            return
        m_left = re.search(r":\s+([A-Za-z0-9_]{1,32})\s+left the game", line)
        if m_left:
            self.log(f"[中文提示] 玩家 {m_left.group(1)} 已退出服务器", key=key)

    def _inspect_server_error(self, line: str, key: str) -> None:
        st = self.instances.get(key)
        if not st:
            return
        checks = [
            ("Address already in use", "端口被占用", f"存档「{key}」使用的端口已被占用，通常是上次服务器没关干净。\n请先结束残留 java.exe，或把端口改成 25566 再启动。"),
            ("UnsupportedClassVersionError", "Java 版本不匹配", f"存档「{key}」的 Java 版本和 MC 版本不匹配！\n请在软件里清除手动指定的 Java，让工具自动匹配正确版本。"),
            ("OutOfMemoryError", "内存不足", f"存档「{key}」内存不够用了，请在上方调大分配内存（如 4G 或 6G）后重启。"),
            ("You need to agree to the EULA", "EULA 未同意", "请勾选【自动同意 Minecraft EULA 协议】后重试。"),
        ]
        for kw, title, msg in checks:
            if kw in line and kw not in st.alerted_errors:
                st.alerted_errors.add(kw)
                self.msg_queue.put(("tip", (title, msg)))

    # ---------------- 运行控制与指令补全 ----------------
    def _get_command_candidates(self, text: str) -> tuple[str, str, list[str]]:
        """
        返回 (前缀保留文本, 当前正在补全的词, 候选列表)
        兼容前导斜杠 /。
        """
        has_slash = text.startswith("/")
        body = text[1:] if has_slash else text
        slash = "/" if has_slash else ""

        parts = body.split(" ")
        trailing_space = body.endswith(" ")
        if trailing_space:
            done_tokens = [t for t in parts[:-1] if t]
            cur_word = ""
        else:
            done_tokens = [t for t in parts[:-1] if t]
            cur_word = parts[-1]

        cur_low = cur_word.lower()
        prefix = slash + (" ".join(done_tokens) + " " if done_tokens else "")

        # 第 1 个词：补全指令名
        if len(done_tokens) == 0:
            matches = [c for c in MC_COMMANDS if c.lower().startswith(cur_low)]
            return prefix, cur_word, matches

        cmd0 = done_tokens[0].lower()
        st = self.instances.get(self.active_key)
        online = sorted(st.online_players) if st else []
        player_pool = online + ["@p", "@a", "@r", "@s", "@e"]

        # 第 2 个词
        if len(done_tokens) == 1:
            pool: list[str] = []
            if cmd0 in MC_SUBCOMMANDS:
                pool.extend(MC_SUBCOMMANDS[cmd0])
            if cmd0 in MC_PLAYER_ARG_CMDS:
                pool.extend(player_pool)
            # 去重保序
            dedup = list(dict.fromkeys(pool))
            matches = [w for w in dedup if w.lower().startswith(cur_low)]
            return prefix, cur_word, matches

        # 第 3 个词
        cmd1 = done_tokens[1].lower()
        pool3: list[str] = []
        if (cmd0, cmd1) in MC_SECOND_ARG:
            pool3.extend(MC_SECOND_ARG[(cmd0, cmd1)])
        elif cmd0 == "gamemode" and cmd1 in ("survival", "creative", "adventure", "spectator"):
            pool3.extend(player_pool)
        elif cmd0 == "gamerule":
            pool3.extend(["true", "false"])
        elif cmd0 == "whitelist" and cmd1 in ("add", "remove"):
            pool3.extend(online)
        elif cmd0 in ("tp", "teleport"):
            pool3.extend(player_pool)

        dedup3 = list(dict.fromkeys(pool3))
        matches = [w for w in dedup3 if w.lower().startswith(cur_low)]
        return prefix, cur_word, matches

    def _desc_for_token(self, token: str, cmd0: str = "") -> str:
        if token == "clear" and cmd0 == "weather":
            return "晴天"
        if token in MC_CMD_DESC:
            return MC_CMD_DESC[token]
        st = self.instances.get(self.active_key)
        if st and token in st.online_players:
            return "当前在线玩家"
        return ""

    def _format_hint_with_desc(self, text: str, matches: list[str], active_idx: int = 0) -> str:
        tokens = text.lstrip("/").split(" ")
        cmd0 = tokens[0].lower() if tokens else ""
        focus = matches[active_idx] if matches else ""
        desc = self._desc_for_token(focus, cmd0)
        preview = "  ".join(
            f"[{m}]" if (len(matches) > 1 and i == active_idx) else m
            for i, m in enumerate(matches[:8])
        )
        more = f" (+{len(matches) - 8})" if len(matches) > 8 else ""
        base = f"Tab 候选：{preview}{more}"
        return f"{base}   ｜   {focus}：{desc}" if desc else base

    def _hide_cmd_popup(self) -> None:
        if self._cmd_popup is not None:
            try:
                self._cmd_popup.withdraw()
            except Exception:
                pass
        self._cmd_popup_matches = []

    def _apply_popup_choice(self, chosen: str) -> None:
        prefix = self._cmd_popup_prefix
        new_text = prefix + chosen
        self.cmd_var.set(new_text)
        self.cmd_entry.focus_set()
        self.cmd_entry.icursor("end")
        cmd0 = new_text.lstrip("/").split(" ", 1)[0].lower()
        desc = self._desc_for_token(chosen, cmd0)
        tip = f"已填入：{chosen}   ｜   {desc}（直接按回车发送，或继续空格输入参数）" if desc else f"已填入：{chosen}（直接按回车发送）"
        self.cmd_hint_label.configure(text=tip, fg="#34D399")
        self._tab_state["prefix_key"] = None
        self._hide_cmd_popup()

    def _show_cmd_popup(self, text: str, prefix: str, matches: list[str], active_idx: int = 0) -> None:
        if not matches:
            self._hide_cmd_popup()
            return
        shown = matches[:8]
        self._cmd_popup_prefix = prefix
        self._cmd_popup_matches = shown
        self._cmd_popup_idx = max(0, min(active_idx, len(shown) - 1))

        if self._cmd_popup is None or not self._cmd_popup.winfo_exists():
            pop = tk.Toplevel(self.root)
            pop.overrideredirect(True)
            pop.configure(bg="#334155")
            pop.attributes("-topmost", True)
            self._cmd_popup = pop
        else:
            pop = self._cmd_popup
            for child in pop.winfo_children():
                child.destroy()

        s = self.S
        container = tk.Frame(pop, bg="#0F172A", bd=1, relief="solid")
        container.pack(fill="both", expand=True)

        tokens = text.lstrip("/").split(" ")
        cmd0 = tokens[0].lower() if tokens else ""
        self._cmd_popup_rows = []

        for idx, item in enumerate(shown):
            is_active = idx == self._cmd_popup_idx
            bg = "#1E3A8A" if is_active else "#0F172A"
            row = tk.Frame(container, bg=bg, cursor="hand2", padx=s(10), pady=s(4))
            row.pack(fill="x")
            lbl_cmd = tk.Label(
                row,
                text=item,
                bg=bg,
                fg="#7DD3FC" if not is_active else "#FFFFFF",
                font=("Consolas", 10, "bold"),
                anchor="w",
                width=18,
            )
            lbl_cmd.pack(side="left")
            desc = self._desc_for_token(item, cmd0)
            lbl_desc = tk.Label(
                row,
                text=desc,
                bg=bg,
                fg="#CBD5E1" if not is_active else "#E2E8F0",
                font=("Microsoft YaHei UI", 9),
                anchor="w",
            )
            lbl_desc.pack(side="left", fill="x", expand=True, padx=(s(6), 0))

            def _bind_row(r_frame, l1, l2, choice, i):
                def _on_enter(_e):
                    for j, rf in enumerate(self._cmd_popup_rows):
                        nbg = "#1E3A8A" if j == i else "#0F172A"
                        rf.configure(bg=nbg)
                        for w in rf.winfo_children():
                            w.configure(bg=nbg)
                    self._cmd_popup_idx = i

                def _on_click(_e):
                    self._apply_popup_choice(choice)

                for w in (r_frame, l1, l2):
                    w.bind("<Enter>", _on_enter)
                    w.bind("<Button-1>", _on_click)

            _bind_row(row, lbl_cmd, lbl_desc, item, idx)
            self._cmd_popup_rows.append(row)

        if len(matches) > len(shown):
            tk.Label(
                container,
                text=f"还有 {len(matches) - len(shown)} 条匹配，继续输入字母可缩小范围...",
                bg="#1E293B",
                fg="#94A3B8",
                font=("Microsoft YaHei UI", 8),
                anchor="w",
                padx=s(10),
                pady=s(2),
            ).pack(fill="x")

        self.cmd_entry.update_idletasks()
        pop.update_idletasks()
        pop_w = max(self.cmd_entry.winfo_width(), s(480))
        pop_h = pop.winfo_reqheight()
        x = self.cmd_entry.winfo_rootx()
        y = self.cmd_entry.winfo_rooty() - pop_h - s(4)
        if y < 0:
            y = self.cmd_entry.winfo_rooty() + self.cmd_entry.winfo_height() + s(4)
        pop.geometry(f"{pop_w}x{pop_h}+{x}+{y}")
        pop.deiconify()

    def on_cmd_keyrelease(self, event) -> None:
        if event.keysym in ("Tab", "Up", "Down", "Return", "Escape", "Shift_L", "Shift_R", "Control_L", "Control_R"):
            return
        self._tab_state["prefix_key"] = None
        text = self.cmd_var.get()
        if not text:
            self._hide_cmd_popup()
            self.cmd_hint_label.configure(
                text="提示：支持 / 开头，鼠标点击浮窗候选或按 Tab 自动补全，↑/↓ 翻历史",
                fg="#94A3B8",
            )
            return
        prefix, _, matches = self._get_command_candidates(text)
        if matches:
            self.cmd_hint_label.configure(
                text=self._format_hint_with_desc(text, matches, 0),
                fg="#38BDF8",
            )
            self._show_cmd_popup(text, prefix, matches, 0)
        else:
            self._hide_cmd_popup()
            cmd0 = text.lstrip("/").split(" ", 1)[0].lower()
            desc = MC_CMD_DESC.get(cmd0, "")
            if desc:
                self.cmd_hint_label.configure(text=f"{cmd0}：{desc}", fg="#94A3B8")
            else:
                self.cmd_hint_label.configure(text="无匹配补全项", fg="#64748B")

    def on_cmd_tab(self, _event):
        cur_text = self.cmd_var.get()
        state = self._tab_state
        # 如果连续按 Tab 且文本就是上次补全出的结果，则循环切换下一个候选
        if state["prefix_key"] is not None and state["matches"]:
            prefix, matches = state["prefix_key"], state["matches"]
            idx = (state["idx"] + 1) % len(matches)
            state["idx"] = idx
            chosen = matches[idx]
            new_text = prefix + chosen
            self.cmd_var.set(new_text)
            self.cmd_entry.icursor("end")
            self.cmd_hint_label.configure(
                text=self._format_hint_with_desc(new_text, matches, idx),
                fg="#38BDF8",
            )
            self._show_cmd_popup(new_text, prefix, matches, idx)
            return "break"

        prefix, cur_word, matches = self._get_command_candidates(cur_text)
        if not matches:
            self._hide_cmd_popup()
            return "break"
        state["prefix_key"] = prefix
        state["matches"] = matches
        state["idx"] = 0
        new_text = prefix + matches[0]
        self.cmd_var.set(new_text)
        self.cmd_entry.icursor("end")
        if len(matches) > 1:
            self.cmd_hint_label.configure(
                text=self._format_hint_with_desc(new_text, matches, 0),
                fg="#38BDF8",
            )
            self._show_cmd_popup(new_text, prefix, matches, 0)
        else:
            cmd0 = new_text.lstrip("/").split(" ", 1)[0].lower()
            desc = self._desc_for_token(matches[0], cmd0)
            tip = f"已补全：{matches[0]}   ｜   {desc}" if desc else f"已补全：{matches[0]}"
            self.cmd_hint_label.configure(text=tip, fg="#34D399")
            self._hide_cmd_popup()
        return "break"

    def on_cmd_history(self, delta: int):
        if not self.cmd_history:
            return "break"
        self._tab_state["prefix_key"] = None
        new_idx = max(0, min(len(self.cmd_history), self.cmd_hist_idx + delta))
        self.cmd_hist_idx = new_idx
        if new_idx == len(self.cmd_history):
            self.cmd_var.set("")
        else:
            self.cmd_var.set(self.cmd_history[new_idx])
        self.cmd_entry.icursor("end")
        return "break"

    def send_command(self) -> None:
        raw = self.cmd_var.get().strip()
        if not raw:
            return
        self._hide_cmd_popup()
        self.cmd_var.set("")
        self._tab_state["prefix_key"] = None
        self.cmd_hint_label.configure(
            text="提示：支持 / 开头，按 Tab 自动补全指令与在线玩家，↑/↓ 翻历史记录",
            fg="#94A3B8",
        )
        # 记录历史
        if not self.cmd_history or self.cmd_history[-1] != raw:
            self.cmd_history.append(raw)
        self.cmd_hist_idx = len(self.cmd_history)

        # 服务器控制台接收不带前导 / 的指令
        cmd = raw.lstrip("/").strip()
        if not cmd:
            return
        if not self.server_proc or self.server_proc.poll() is not None or not self.server_proc.stdin:
            self.log("[提示] 服务器当前未运行，无法发送指令。")
            return
        try:
            self.server_proc.stdin.write(cmd + "\n")
            self.server_proc.stdin.flush()
            self.log(f"> {cmd}")
        except Exception as e:
            self.log(f"[错误] 指令发送失败：{e}")

    def stop_server(self) -> None:
        if not self.server_proc or self.server_proc.poll() is not None:
            return
        try:
            assert self.server_proc.stdin is not None
            self.log("正在发送安全关服指令 stop ...")
            self.server_proc.stdin.write("stop\n")
            self.server_proc.stdin.flush()
        except Exception as e:
            self.log(f"[提示] 发送 stop 失败：{e}")

    def make_op(self) -> None:
        name = self.op_name_var.get().strip()
        if not name:
            messagebox.showwarning("提示", "请先选择或输入要设为管理员的游戏 ID。")
            return
        if not self.server_proc or self.server_proc.poll() is not None or not self.server_proc.stdin:
            messagebox.showwarning("提示", "请先启动服务器，等看到开服成功后再设为管理员。")
            return
        try:
            self.server_proc.stdin.write(f"op {name}\n")
            self.server_proc.stdin.flush()
            self.log(f"> op {name}（已发送设为管理员指令）")
        except Exception as e:
            self.log(f"[错误] 设置 OP 失败：{e}")

    def remove_op(self) -> None:
        name = self.op_name_var.get().strip()
        if not name:
            messagebox.showwarning("提示", "请先选择或输入要取消管理员的游戏 ID。")
            return
        if not self.server_proc or self.server_proc.poll() is not None or not self.server_proc.stdin:
            messagebox.showwarning("提示", "请先启动服务器后再取消管理员。")
            return
        try:
            self.server_proc.stdin.write(f"deop {name}\n")
            self.server_proc.stdin.flush()
            self.log(f"> deop {name}（已发送取消管理员指令）")
        except Exception as e:
            self.log(f"[错误] 取消 OP 失败：{e}")

    def backup_world(self) -> None:
        sdir = self.current_server_dir
        if not sdir or not (sdir / "world").exists():
            messagebox.showinfo("提示", "当前还没有检测到 world 存档文件夹，请先开过一次服。")
            return
        backups_dir = sdir / "backups"
        backups_dir.mkdir(exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        out_zip = backups_dir / f"world_{ts}.zip"
        self.log(f"正在备份存档到 {out_zip.name} ...")

        def worker():
            try:
                world_dir = sdir / "world"
                with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for fp in world_dir.rglob("*"):
                        if fp.is_file():
                            zf.write(fp, fp.relative_to(sdir))
                self.log(f"备份完成：{out_zip}")
            except Exception as e:
                self.log(f"[错误] 备份失败（建议先安全关服再备份）：{e}")

        threading.Thread(target=worker, daemon=True).start()

    def open_server_dir(self) -> None:
        target = self.current_server_dir or Path(self.server_root_var.get().strip())
        target.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(target))
        except Exception as e:
            self.log(f"[错误] 无法打开目录：{e}")

    def build_diagnostic_text(self) -> str:
        """收集环境、网络、Java、存档配置与最新日志，生成纯文本排错报告"""
        lines: list[str] = []
        lines.append("============================================================")
        lines.append(f" {APP_TITLE} 排错报告")
        lines.append(f" 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append("============================================================")
        lines.append("")
        lines.append("[1. 系统与屏幕环境]")
        lines.append(f"系统版本：{platform.platform()}")
        lines.append(f"屏幕参数：{self.root.winfo_screenwidth()}x{self.root.winfo_screenheight()} (DPI缩放 {self.scale:.2f}x)")
        lines.append(f"软件目录：{self.base_dir}")
        lines.append(f"数据目录：{self.data_dir}")
        lines.append(f"存档根目录：{self.server_root_var.get()}")
        try:
            usage = shutil.disk_usage(str(self.data_dir if self.data_dir.exists() else self.base_dir))
            lines.append(f"数据盘可用空间：{usage.free / (1024**3):.1f} GB / {usage.total / (1024**3):.1f} GB")
        except Exception:
            pass

        lines.append("")
        lines.append("[2. 网络与防火墙]")
        active_r, cached_r, lan_ip = detect_radmin_and_lan_ips()
        port = self._get_port()
        fw_ok = check_firewall_rule(port)
        lines.append(f"Radmin VPN 运行中 IP：{active_r or '未运行'}")
        if cached_r:
            lines.append(f"Radmin VPN 历史网卡 IP：{cached_r}（客户端界面未打开）")
        lines.append(f"局域网 IP：{lan_ip or '未检测到'}")
        lines.append(f"当前端口：{port} | Windows 防火墙放行：{'是' if fw_ok else '否'}")

        lines.append("")
        lines.append("[3. 本机与便携 Java 环境]")
        javas = find_local_javas(self.runtime_root)
        if javas:
            for ver, jp in javas:
                lines.append(f"  - Java {ver}: {jp}")
        else:
            lines.append("  - 未检测到任何 Java")

        lines.append("")
        lines.append("[4. 当前存档配置]")
        lines.append(f"存档标识：{self.active_key or '(未选中/新建中)'}")
        lines.append(f"存档名称：{self.instance_name_var.get()}")
        lines.append(f"MC 版本：{self.selected_version.get()}")
        lines.append(f"内存/端口：{self.mem_var.get()}G / {port} | 离线模式：{self.offline_mode_var.get()}")
        sdir = self.current_server_dir
        if sdir:
            jp = sdir / "server.jar"
            lines.append(f"存档目录：{sdir}")
            lines.append(f"server.jar：{'存在 (' + f'{jp.stat().st_size / (1024*1024):.1f} MB' + ')' if jp.exists() else '不存在'}")
            lines.append(f"world 存档：{'存在' if (sdir / 'world').exists() else '不存在'}")

        lines.append("")
        lines.append("[5. 控制台最近日志 (最多 200 行)]")
        st = self.instances.get(self.active_key)
        if st and st.log_lines:
            lines.extend(st.log_lines[-200:])
        else:
            raw_ui = self.log_widget.get("1.0", "end").strip()
            lines.extend(raw_ui.splitlines()[-200:] if raw_ui else ["(无日志)"])

        if sdir:
            latest_log = sdir / "logs" / "latest.log"
            if latest_log.exists():
                lines.append("")
                lines.append("[6. 服务端 logs/latest.log 末尾 150 行]")
                try:
                    t = latest_log.read_text(encoding="utf-8", errors="replace").splitlines()
                    lines.extend(t[-150:])
                except Exception as e:
                    lines.append(f"(读取失败：{e})")

            crash_dir = sdir / "crash-reports"
            if crash_dir.exists():
                crashes = sorted(crash_dir.glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
                if crashes:
                    lines.append("")
                    lines.append(f"[7. 最新崩溃报告：{crashes[0].name} 末尾 120 行]")
                    try:
                        ct = crashes[0].read_text(encoding="utf-8", errors="replace").splitlines()
                        lines.extend(ct[-120:])
                    except Exception as e:
                        lines.append(f"(读取失败：{e})")

        raw_report = "\r\n".join(lines) + "\r\n"
        # 自动脱敏路径中的 Windows 用户名，保护买家隐私
        home_str = str(Path.home())
        user_name = Path.home().name
        if user_name:
            raw_report = re.sub(
                re.escape(home_str),
                r"C:\\Users\\<USER>",
                raw_report,
                flags=re.I,
            )
            raw_report = re.sub(
                rf"([A-Za-z]:[\\/]+Users[\\/]+){re.escape(user_name)}(?=[\\/]|$|\s)",
                r"\1<USER>",
                raw_report,
                flags=re.I,
            )
        return raw_report

    def export_diagnostic_report(self) -> None:
        self.log("正在收集环境与日志生成排错报告...")

        def worker():
            try:
                text = self.build_diagnostic_text()
                desktop = Path.home() / "Desktop"
                out_dir = desktop if desktop.exists() else self.data_dir
                out_dir.mkdir(parents=True, exist_ok=True)
                ts = time.strftime("%Y%m%d_%H%M%S")
                out_path = out_dir / f"MC开服排错报告_{ts}.txt"
                out_path.write_bytes(text.encode("utf-8"))
                self.log(f"[完成] 排错报告已生成：{out_path}")
                self.root.after(0, lambda: self._after_export_report(out_path))
            except Exception as e:
                self.log(f"[错误] 生成排错报告失败：{e}")
                self.msg_queue.put(("tip", ("导出失败", str(e))))

        threading.Thread(target=worker, daemon=True).start()

    def _after_export_report(self, out_path: Path) -> None:
        try:
            subprocess.Popen(["explorer", "/select,", str(out_path)])
        except Exception:
            pass
        messagebox.showinfo(
            "排错报告已生成",
            f"已保存到：\n{out_path}\n\n直接把这个 txt 文件发给客服/朋友，就能快速定位问题！",
        )

    def on_close(self) -> None:
        running = [k for k, st in self.instances.items() if st.is_running()]
        if running:
            names = "、".join(running)
            ans = messagebox.askyesnocancel(
                "仍有服务器在运行",
                f"以下服务器仍在运行中：{names}\n直接退出可能导致存档损坏。\n\n"
                "• 点【是】：全部发送 stop 安全关服并退出\n"
                "• 点【否】：留着窗口不关\n"
                "• 点【取消】：返回软件",
            )
            if ans is True:
                for k in running:
                    st = self.instances[k]
                    try:
                        if st.proc and st.proc.stdin:
                            st.proc.stdin.write("stop\n")
                            st.proc.stdin.flush()
                    except Exception:
                        pass
                self.root.after(1800, self.root.destroy)
            return
        self.cancel_event.set()
        self.root.destroy()


def main() -> None:
    enable_high_dpi()
    root = tk.Tk()
    MCQuickServerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
