# -*- coding: utf-8 -*-
"""
MC 原版一键开服器 v3.0 - 现代桌面版 (pywebview + Edge WebView2)
100% 复用 mc_quick_server.py 已验证的核心后端逻辑，搭配现代多页暗黑前端界面。
"""

from __future__ import annotations

import os
import gzip
import json
import mc_storage as storage
import inspect
import tempfile
import uuid
from functools import wraps
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
import zipfile
from pathlib import Path

try:
    import webview
except Exception:
    webview = None

import mc_quick_server as core
import mc_features as features
import mc_manifest
from mc_status import mc_status_ping, parse_address
from mc_client import is_valid_username
from mc_client import ClientManager, get_total_ram_gb, recommended_client_mem_gb

APP_NAME = "MC 原版一键开服器"
APP_VERSION = "v1.4.2"


def _safe_int(val, default: int, lo: int | None = None, hi: int | None = None) -> int:
    if val is None or val == "" or isinstance(val, bool):
        out = default
    else:
        try:
            out = int(val)
        except (TypeError, ValueError):
            out = default
    if lo is not None:
        out = max(lo, out)
    if hi is not None:
        out = min(hi, out)
    return out


class AnimatedSplash:
    """独立轻量启动进度窗（支持平滑动画百分比条与实时中文状态提示）"""

    def __init__(self, title: str = APP_NAME, version: str = APP_VERSION):
        self.title = title
        self.version = version
        self._target_pct = 8.0
        self._cur_pct = 0.0
        self._status = "正在启动程序环境…"
        self._closing = False
        self._fast_to_full = False
        self._full = threading.Event()
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def set_progress(self, pct: float, status: str | None = None) -> None:
        self._target_pct = max(self._target_pct, min(100.0, float(pct)))
        if status:
            self._status = status

    def finish_to_full(self, wait: float = 1.5) -> None:
        """平滑快速推满到 100% 并等待真正绘制完成（暂不关闭进度窗）"""
        self._target_pct = 100.0
        self._status = "加载完成，正在进入界面…"
        self._fast_to_full = True
        self._full.wait(timeout=wait)

    def finish(self, wait: float = 0.8) -> None:
        if self._closing:
            return
        self._target_pct = 100.0
        self._status = "加载完成，正在进入界面…"
        self._fast_to_full = True
        self._closing = True
        self._done.wait(timeout=wait)
        if self._thread.is_alive():
            self._thread.join(timeout=0.6)

    def _run(self) -> None:
        try:
            import ctypes
            import tkinter as tk

            # 启用高分屏 DPI 感知，确保 1080P / 2K / 4K 清晰且比例一致
            dpi = 96
            try:
                ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
            except Exception:
                try:
                    ctypes.windll.shcore.SetProcessDpiAwareness(2)
                except Exception:
                    try:
                        ctypes.windll.user32.SetProcessDPIAware()
                    except Exception:
                        pass
            try:
                dpi = int(ctypes.windll.user32.GetDpiForSystem())
            except Exception:
                dpi = 96
            scale = max(1.0, min(2.5, dpi / 96.0))

            def S(val: float) -> int:
                return int(round(val * scale))

            root = tk.Tk()
            try:
                root.tk.call("tk", "scaling", dpi / 72.0)
            except Exception:
                pass
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            W, H = S(480), S(236)
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            x = (sw - W) // 2
            y = (sh - H) // 2
            root.geometry(f"{W}x{H}+{x}+{y}")
            root.configure(bg="#FFFFFF")

            cv = tk.Canvas(root, width=W, height=H, bg="#FFFFFF", highlightthickness=0)
            cv.pack(fill="both", expand=True)

            # 外边框与顶部高光线
            cv.create_rectangle(S(1), S(1), W - S(2), H - S(2), outline="#E2E8F0", width=max(1, S(2)))
            cv.create_rectangle(S(150), 0, S(330), max(2, S(3)), fill="#10B981", outline="")

            # 像素风 MC 小草块 Logo
            bs = S(52)
            bx = (W - bs) // 2
            by = S(28)
            cv.create_rectangle(bx - S(4), by - S(4), bx + bs + S(4), by + bs + S(4), fill="#ECFDF5", outline="#10B981", width=1)
            cv.create_rectangle(bx, by, bx + bs, by + bs, fill="#795548", outline="")
            cv.create_rectangle(bx, by, bx + bs, by + S(17), fill="#22C55E", outline="")
            cv.create_rectangle(bx, by + S(12), bx + bs, by + S(19), fill="#16A34A", outline="")
            for dx, dh in ((5, 9), (16, 12), (30, 8), (41, 11)):
                cv.create_rectangle(bx + S(dx), by + S(18), bx + S(dx + 7), by + S(18 + dh), fill="#16A34A", outline="")
            for dx, dy in ((8, 34), (24, 39), (37, 32), (17, 43)):
                cv.create_rectangle(bx + S(dx), by + S(dy), bx + S(dx + 5), by + S(dy + 4), fill="#5D4037", outline="")

            # 标题与副标题（使用与 DPI 匹配的点号字号）
            cv.create_text(W // 2, S(106), text=self.title, fill="#0F172A", font=("Microsoft YaHei UI", 16, "bold"))
            cv.create_text(W // 2, S(132), text=f"{self.version}  ·  Radmin VPN 联机版  ·  正在初始化", fill="#059669", font=("Microsoft YaHei UI", 9))

            # 进度条轨道与百分比
            bar_x1, bar_x2, bar_y1, bar_y2 = S(64), W - S(64), S(166), S(176)
            cv.create_rectangle(bar_x1, bar_y1, bar_x2, bar_y2, fill="#E2E8F0", outline="#CBD5E1", width=1)
            fill_id = cv.create_rectangle(bar_x1, bar_y1, bar_x1 + S(2), bar_y2, fill="#10B981", outline="")
            shine_id = cv.create_rectangle(bar_x1, bar_y1, bar_x1 + S(2), bar_y1 + max(2, S(3)), fill="#34D399", outline="")
            pct_id = cv.create_text(W // 2, S(194), text="0%", fill="#059669", font=("Cascadia Code", 10, "bold"))
            status_id = cv.create_text(W // 2, S(216), text=self._status, fill="#64748B", font=("Microsoft YaHei UI", 9))

            finish_ticks = [0]
            start_ts = time.time()
            shimmer_pos = [0.0]

            def tick():
                elapsed = time.time() - start_ts
                if self._closing or self._fast_to_full:
                    # 快速平滑推进到 100%
                    self._cur_pct += max(4.5, (100.0 - self._cur_pct) * 0.48)
                    if self._cur_pct >= 99.6:
                        self._cur_pct = 100.0
                        self._full.set()
                        if self._closing:
                            finish_ticks[0] += 1
                    status_display = self._status
                else:
                    # 更平滑的渐进曲线：不提前冲到 94% 僵死，且持续显示流动光条和秒数
                    if self._cur_pct < self._target_pct:
                        self._cur_pct += max(0.5, (self._target_pct - self._cur_pct) * 0.14)
                    elif self._cur_pct < 98.0:
                        step = max(0.04, (98.5 - self._cur_pct) * 0.008)
                        self._cur_pct = min(98.0, self._cur_pct + step)
                    if elapsed >= 2.0 and "界面引擎" in self._status:
                        status_display = f"{self._status}（{int(elapsed)}s）"
                    else:
                        status_display = self._status

                ratio = max(0.0, min(1.0, self._cur_pct / 100.0))
                fx = bar_x1 + int((bar_x2 - bar_x1) * ratio)
                cv.coords(fill_id, bar_x1, bar_y1, max(bar_x1 + S(2), fx), bar_y2)
                # 动态流动高光段（即使等待内核时也在平滑滑动）
                fill_w = max(1, fx - bar_x1)
                shimmer_w = min(S(56), fill_w)
                shimmer_pos[0] = (shimmer_pos[0] + S(5)) % max(1, fill_w + shimmer_w)
                sx1 = max(bar_x1, min(fx - shimmer_w, bar_x1 + int(shimmer_pos[0]) - shimmer_w))
                sx2 = min(fx, sx1 + shimmer_w)
                cv.coords(shine_id, sx1, bar_y1, max(sx1 + 1, sx2), bar_y2)
                cv.itemconfigure(pct_id, text=f"{int(round(self._cur_pct))}%")
                cv.itemconfigure(status_id, text=status_display)

                if self._closing and finish_ticks[0] >= 3:
                    root.quit()
                    return
                root.after(40, tick)

            root.after(20, tick)
            root.mainloop()
            try:
                cv.destroy()
                root.destroy()
            except Exception:
                pass
            cv = None
            root = None
            self._done.set()
        except Exception:
            self._done.set()


def resource_path(rel_path: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / rel_path
    return Path(__file__).resolve().parent / rel_path


def classify_log_level(line: str) -> str:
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
    return "normal"


class ServerRuntime:
    def __init__(self, key: str, server_dir: Path):
        self.key = key
        self.server_dir = server_dir
        self.proc: subprocess.Popen | None = None
        self.monitor = features.Monitor()
        self.whitelist_notice = False
        self.tps_lock = threading.Lock()
        self.deploy_cancel = threading.Event()
        self.stopping = False
        self.backup_status = ""
        self.backup_revision = 0
        self.deploy_jar = ""
        self.deploy_java = ""
        self.log_total = 0
        self.restoring = False
        self.logs: list[dict] = []  # [{"t": text, "l": level}]
        self.online_players: set[str] = set()
        self.alerted: set[str] = set()
        self.progress_pct: float = 0.0
        self.progress_text: str = "就绪"
        self.busy: bool = False
        self.crash_diag: dict | None = None
        self.backing_up: bool = False
        self.last_auto_backup_ts: float = 0.0
        self.lock = threading.Lock()
        self.stdin_lock = threading.Lock()

    def write_stdin(self, payload: str) -> None:
        with self.stdin_lock:
            proc = self.proc
            if not proc or proc.poll() is not None or not proc.stdin:
                raise RuntimeError("该服务器当前未运行")
            proc.stdin.write(payload)
            proc.stdin.flush()

    def logs_since(self, cursor):
        with self.lock:
            pending = self.log_total - cursor
            return (self.logs[-pending:] if pending > 0 else []), self.log_total

    def occupied(self):
        return self.proc is not None or self.busy or self.restoring or self.backing_up

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def add_log(self, text: str) -> None:
        lvl = classify_log_level(text)
        with self.lock:
            self.log_total += 1
            self.logs.append({"t": text, "l": lvl})
            if len(self.logs) > 1000:
                self.logs = self.logs[-1000:]


def serialized(method):
    """Guard check-and-reserve operations; workers release reservations on completion."""
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._state_lock:
            try:
                return method(self, *args, **kwargs)
            except (OSError, ValueError) as exc:
                return {"ok": False, "error": str(exc)}
    # pywebview uses getfullargspec to expose positional arguments to JS.
    call.__signature__ = inspect.signature(method)
    return call


class BridgeAPI:
    def __init__(self):
        self._state_lock = threading.RLock()
        self._window: webview.Window | None = None
        self.base_dir = core.app_base_dir()
        self.user_cfg = core.load_user_config()
        self._release = None
        self._update_lock = threading.Lock()
        self._downloading_update = False
        self._update_cancel = threading.Event()
        self._update_progress = {"downloading": False, "pct": 0.0, "done_mb": 0.0, "total_mb": 0.0}
        self._port_suggestion = (0, 25565)
        self._pending_net_port: int | None = None
        self._net_lock = threading.Lock()
        self._tray = None
        self._tray_icon_bytes: bytes | None = None
        try:
            self._tray_icon_bytes = resource_path("ui/app.ico").read_bytes()
        except OSError:
            self._tray_icon_bytes = None
        self._client_limit = 0
        saved = self.user_cfg.get("data_dir", "")
        agreed = bool(self.user_cfg.get("agreed_disclaimer", False))
        self.needs_setup = not (isinstance(saved, str) and saved.strip()) or (not agreed)
        base_low = str(self.base_dir).lower()
        self.location_warn = ""
        if any(k in base_low for k in ("\\downloads", "\\desktop", "\\appdata\\local\\temp")):
            if "\\downloads" in base_low:
                self.location_warn = "检测到当前程序在「下载」文件夹，常被系统定期清理，建议把存档放到下方专门目录。"
            elif "\\desktop" in base_low:
                self.location_warn = "检测到当前程序在「桌面」，建议把存档放到下方专门目录以免弄乱桌面或误删。"
            else:
                self.location_warn = "检测到当前程序在临时目录，请把存档放到下方专门目录以免丢失。"

        if self.needs_setup:
            default_dir = core.default_recommended_data_dir()
            self.data_dir, self.server_root = core.normalize_data_and_server_root(default_dir)
        else:
            self.data_dir, self.server_root = core.normalize_data_and_server_root(Path(saved.strip()))

        self.runtime_root = self.data_dir / "runtime"
        self.manifest_versions = mc_manifest.cached(self.user_cfg.get("download_source"))
        self.version_map = {v["id"]: v for v in self.manifest_versions}
        self.manifest_revision = 0
        self.loading_versions: bool = False
        self.instances: dict[str, ServerRuntime] = {}
        self.instance_metas: dict[str, dict] = {}
        self.active_key: str = str(self.user_cfg.get("last_instance", ""))
        self.global_total = 0
        self.global_logs: list[dict] = []
        self.global_lock = threading.Lock()

        self.radmin_ip: str | None = None
        self.cached_radmin_ip: str | None = None
        self.lan_ip: str | None = None
        self.fw_status: dict[int, bool] = {}

        self.custom_target = ""
        self.custom_jar: str = ""
        self.custom_java: str = ""
        self.cancel_event = threading.Event()
        self._net_busy = False
        self._shutting_down = False
        self._exiting = False
        self._shutdown_lock = threading.Lock()
        self.client = ClientManager(
            get_data_dir_fn=lambda: self.data_dir,
            get_runtime_root_fn=lambda: self.runtime_root,
            get_version_meta_fn=lambda v: self.version_map.get(v),
            get_download_source_fn=lambda: self.user_cfg.get("download_source", "auto"),
        )

        self._reload_instances(select_first=True)
        threading.Thread(target=self._auto_backup_loop, daemon=True).start()

    def attach_window(self, win: webview.Window) -> None:
        self._window = win
        # 启动后后台异步拉取版本清单与网络状态
        self.refresh_versions()
        self.refresh_network(25565)

    # ---------------- 内部工具 ----------------
    def _get_rt(self, key: str, server_dir: Path | None = None) -> ServerRuntime:
        rt = self.instances.get(key)
        if rt is None:
            rt = ServerRuntime(key, server_dir or (self.server_root / key))
            self.instances[key] = rt
        elif server_dir is not None:
            rt.server_dir = server_dir
        return rt

    def _log(self, msg: str, key: str | None = None) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        target = key if key is not None else self.active_key
        if target and target in self.instances:
            self.instances[target].add_log(line)
        else:
            with self.global_lock:
                self.global_total += 1
                self.global_logs.append({"t": line, "l": classify_log_level(line)})
                if len(self.global_logs) > 400:
                    self.global_logs = self.global_logs[-400:]

    def _log_raw(self, raw: str, key: str) -> None:
        clean = raw.rstrip("\r\n")
        rt = self.instances.get(key)
        if not rt:
            return
        rt.add_log(clean)
        if re.search(r"(?:lost connection:|disconnecting ).*(?:not white-?listed|not on the whitelist|白名单)", clean, re.I):
            rt.whitelist_notice = True
        elif re.search(r"whitelist is (?:now|already) turned off\s*$", clean, re.I):
            rt.whitelist_notice = False
        self._inspect_players(clean, rt)
        self._inspect_tips(clean, rt, key)
        self._inspect_errors(clean, rt, key)

    @staticmethod
    def _strip_log_body(line: str) -> tuple[str, bool]:
        """剥离服务端日志头，并返回 (正文, 是否为玩家聊天/公告行)"""
        m = re.match(r"^(?:\[\d{2}:\d{2}:\d{2}\]\s*)?(?:\[[^\]\r\n]*?(?:INFO|WARN|ERROR|FATAL)\]:\s*)?(.*)$", line)
        body = m.group(1) if m else line
        is_chat = body.startswith(("<", "[Not Secure] <", "* ", "[Server] "))
        return body, is_chat

    def _inspect_players(self, line: str, rt: ServerRuntime) -> None:
        body, is_chat = self._strip_log_body(line)
        if is_chat:
            return
        m_join = re.fullmatch(r"([A-Za-z0-9_]{1,32})(?: \(formerly known as [A-Za-z0-9_]{1,32}\))? joined the game", body)
        if m_join:
            rt.online_players.add(m_join.group(1))
            return
        m_left = re.fullmatch(r"([A-Za-z0-9_]{1,32}) left the game", body)
        if m_left:
            rt.online_players.discard(m_left.group(1))
            return
        m_list = re.fullmatch(r"There are \d+ of a max of \d+ players online:\s*(.*)", body, flags=re.I)
        if m_list:
            names = [n.strip() for n in m_list.group(1).split(",") if re.match(r"^[A-Za-z0-9_]{1,32}$", n.strip())]
            rt.online_players = set(names)

    def _inspect_tips(self, line: str, rt: ServerRuntime, key: str) -> None:
        m_done = re.search(r"Done \(([^)]+)\)!", line)
        if m_done and "done" not in rt.alerted:
            rt.alerted.add("done")
            elapsed = m_done.group(1)
            port = int(self.instance_metas.get(key, {}).get("port", 25565))
            rt.progress_pct = 100.0
            rt.crash_diag = None
            rt.last_auto_backup_ts = time.time()
            self._log("====================================================", key=key)
            if self.radmin_ip:
                rt.progress_text = f"开服成功（耗时 {elapsed}）"
                self._log(f"[成功] 开服成功！（耗时 {elapsed}）现在可以进游戏了！", key=key)
                self._log(f"[本机] 自己进服：多人游戏 -> 直接连接 -> 127.0.0.1:{port}", key=key)
                self._log(f"[联机] Radmin VPN 已运行！发给朋友：{self.radmin_ip}:{port}", key=key)
            else:
                rt.progress_text = "开服成功（Radmin 未打开）"
                self._log(f"[成功] 开服成功！（耗时 {elapsed}）目前仅本机/局域网可进！", key=key)
                self._log(f"[本机] 自己进服：多人游戏 -> 直接连接 -> 127.0.0.1:{port}", key=key)
                if self.lan_ip:
                    self._log(f"[内网] 同 Wi-Fi 朋友可连：{self.lan_ip}:{port}", key=key)
                self._log("[提示] Radmin VPN 尚未打开！异地联机请先开启 Radmin 建房并刷新检测。", key=key)
            self._log("[关服] 请点【安全关服 (stop)】，不要强杀进程防炸档！", key=key)
            self._log("====================================================", key=key)
            # 自动下发用户预设的实时游戏规则（兼容 1.21.11+/26.x snake_case 与旧版 camelCase）
            meta = self.instance_metas.get(key, {})
            if meta.get("offline_mode", True) and core.whitelist_setting(rt.server_dir / "server.properties"):
                rt.whitelist_notice = True
                self._log("[提示] 离线服白名单已开启，若好友无法进入，请在「规则与备份」管理白名单。", key=key)
            rules = meta.get("gamerules")
            ver = str(meta.get("version", ""))
            if isinstance(rules, dict) and rules and rt.proc and rt.proc.stdin:
                applied_cnt = 0
                cmds_to_send: list[str] = []
                for rk, rv in rules.items():
                    cmd = core.format_gamerule_command(str(rk), bool(rv), ver)
                    if cmd:
                        cmds_to_send.append(cmd)
                        applied_cnt += 1
                if cmds_to_send:
                    try:
                        rt.write_stdin("\n".join(cmds_to_send) + "\n")
                        self._log(f"[成功] 已自动应用 {applied_cnt} 项预设游戏规则", key=key)
                    except Exception:
                        pass
            return
        if "RUNNING IN OFFLINE/INSECURE MODE" in line and "offline" not in rt.alerted:
            rt.alerted.add("offline")
            self._log("[中文提示] 已关闭正版验证，未买正版的朋友也能进服（正常运行，不是报错）", key=key)
            return
        if "Preparing level" in line and "prep" not in rt.alerted:
            rt.alerted.add("prep")
            self._log("[中文提示] 正在加载/生成世界地图，首次开服稍慢请耐心等待...", key=key)
            return
        m_join = re.search(r":\s+([A-Za-z0-9_]{1,32})\s+joined the game", line)
        if m_join:
            self._log(f"[中文提示] 玩家 {m_join.group(1)} 已进入服务器（可直接一键设为 OP）", key=key)
            return
        m_left = re.search(r":\s+([A-Za-z0-9_]{1,32})\s+left the game", line)
        if m_left:
            self._log(f"[中文提示] 玩家 {m_left.group(1)} 已退出服务器", key=key)

    def _set_crash_diag(self, rt: ServerRuntime, diag: dict, key: str) -> None:
        if rt.crash_diag and rt.crash_diag.get("code") == diag.get("code"):
            return
        rt.crash_diag = diag
        self._log(f"[错误] {diag['title']}：{diag['detail']}", key=key)

    def _match_crash_text(self, line: str) -> dict | None:
        low = line.lower()
        rules: list[tuple[tuple[str, ...], dict]] = [
            (
                ("address already in use", "failed to bind to port", "bindexception"),
                {
                    "code": "port_in_use",
                    "title": "端口被占用",
                    "detail": "当前端口已被残留 Java 或其他程序占用，可一键切到空闲端口并重开。",
                    "action": "switch_free_port",
                    "action_label": "自动换空闲端口并重开",
                },
            ),
            (
                ("unsupportedclassversionerror", "class file version"),
                {
                    "code": "java_mismatch",
                    "title": "Java 版本不匹配",
                    "detail": "当前使用的 Java 版本与该 MC 版本不兼容，建议清除手动指定并让工具自动匹配。",
                    "action": "auto_fix_java",
                    "action_label": "恢复自动匹配 Java 并重开",
                },
            ),
            (
                ("outofmemoryerror",),
                {
                    "code": "heap_oom",
                    "title": "分配内存不足",
                    "detail": "服务器堆内存耗尽崩溃，建议自动调高 2GB 内存后重新启动。",
                    "action": "bump_mem",
                    "action_label": "调高 2GB 内存并重开",
                },
            ),
            (
                ("could not reserve enough space", "cannot allocate memory", "insufficient memory", "paging file is too small"),
                {
                    "code": "native_mem_fail",
                    "title": "系统可用内存不足",
                    "detail": "电脑当前空闲内存/虚拟内存不足以启动该容量，建议调回稳妥的 4GB。",
                    "action": "safe_mem_4g",
                    "action_label": "调回稳妥 4GB 内存并重开",
                },
            ),
            (
                ("you need to agree to the eula",),
                {
                    "code": "eula",
                    "title": "EULA 协议未同意",
                    "detail": "Minecraft 服务端要求同意 eula=true 才能启动。",
                    "action": "fix_eula",
                    "action_label": "自动同意 EULA 并重开",
                },
            ),
            (
                ("already locked", "sessionlock", "session.lock"),
                {
                    "code": "session_lock",
                    "title": "存档锁文件残留",
                    "detail": "上次异常关服留下了 world/session.lock 锁文件，可清理后重新启动。",
                    "action": "unlock_session",
                    "action_label": "清理残留锁文件并重开",
                },
            ),
            (
                ("invalid or corrupt jarfile", "unexpected end of zlib"),
                {
                    "code": "corrupt_jar",
                    "title": "服务端核心损坏",
                    "detail": "server.jar 文件不完整或已损坏，建议删除后重新高速下载。",
                    "action": "redownload_jar",
                    "action_label": "删除损坏核心并重下重开",
                },
            ),
            (
                ("jsonparseexception", "malformedjsonexception", "jsonsyntaxexception"),
                {
                    "code": "corrupt_json",
                    "title": "JSON 配置文件损坏",
                    "detail": "ops/whitelist/usercache 等 JSON 文件格式损坏，可备份后一键重置修复。",
                    "action": "repair_json_configs",
                    "action_label": "修复损坏的配置 JSON 并重开",
                },
            ),
            (
                ("serverhangwatchdog", "a single server tick took"),
                {
                    "code": "watchdog_hang",
                    "title": "卡顿触发看门狗强杀",
                    "detail": "单次世界更新耗时过长导致服务端主动自杀，可关闭 max-tick-time 保护。",
                    "action": "disable_watchdog",
                    "action_label": "关闭卡顿强杀保护并重开",
                },
            ),
            (
                ("cannot assign requested address",),
                {
                    "code": "bad_server_ip",
                    "title": "server-ip 绑定错误",
                    "detail": "server.properties 中填写了本机不存在的 IP 地址，清空即可恢复正常。",
                    "action": "clear_server_ip",
                    "action_label": "清空错误 IP 绑定并重开",
                },
            ),
            (
                ("world was last saved in newer", "newer version"),
                {
                    "code": "world_newer",
                    "title": "存档版本过高（无法降级）",
                    "detail": "当前 world 曾被更高版本 MC 打开过，建议前往备份列表回档到旧备份。",
                    "action": "goto_backups",
                    "action_label": "前往备份列表回档",
                },
            ),
            (
                ("net.minecraft.client.main.main",),
                {
                    "code": "wrong_client_jar",
                    "title": "误选了客户端 JAR",
                    "detail": "检测到启动的是客户端核心而非服务端 server.jar，清除后将自动下载正牌服务端。",
                    "action": "clear_custom_jar",
                    "action_label": "清除误选客户端 JAR 并重开",
                },
            ),
            (
                ("所有下载源均失败", "获取版本详情失败"),
                {
                    "code": "download_fail",
                    "title": "下载核心或清单失败",
                    "detail": "当前下载源连接异常，可一键切换其他下载源并重试。",
                    "action": "switch_source_retry",
                    "action_label": "切换下载源并重试启动",
                },
            ),
        ]
        for keywords, diag in rules:
            if any(kw in low for kw in keywords):
                return dict(diag)
        return None

    def _inspect_errors(self, line: str, rt: ServerRuntime, key: str) -> None:
        _, is_chat = self._strip_log_body(line)
        if is_chat:
            return
        diag = self._match_crash_text(line)
        if diag and diag["code"] not in rt.alerted:
            rt.alerted.add(diag["code"])
            self._set_crash_diag(rt, diag, key)

    def _reload_instances(self, select_first: bool = False) -> None:
        found = core.scan_instances(self.server_root)
        self.instance_metas = {}
        for meta in found:
            key = meta["folder"]
            self.instance_metas[key] = meta
            self._get_rt(key, meta["path"])
        if select_first:
            if found and self.active_key not in self.instance_metas:
                self.active_key = found[0]["folder"]
            elif not found:
                self.active_key = ""

    def _cached_port(self):
        if time.monotonic() >= self._port_suggestion[0]:
            self._port_suggestion = (time.monotonic() + 4, self._suggest_free_port())
        return self._port_suggestion[1]

    def _suggest_free_port(self) -> int:
        import socket as _sock
        used = {storage.number(m.get("port"), 25565, 1, 65535) for m in list(self.instance_metas.values())}
        p = 25565
        while p < 26000:
            if p not in used:
                try:
                    with _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM) as s:
                        s.bind(("127.0.0.1", p))
                        return p
                except OSError:
                    pass
            p += 1
        return p

    # ---------------- 前端调用 API ----------------
    def get_init_data(self) -> dict:
        return {
            "app_name": APP_NAME,
            "version": APP_VERSION,
            "auto_update": self.user_cfg.get("auto_update", True),
            "skip_version": self.user_cfg.get("skip_version", ""),
            "needs_setup": self.needs_setup,
            "location_warn": self.location_warn,
            "data_dir": str(self.data_dir),
            "server_root": str(self.server_root),
            "custom_jar": self.custom_jar,
            "custom_java": self.custom_java,
            "commands": core.MC_COMMANDS,
            "subcommands": core.MC_SUBCOMMANDS,
            "second_arg": {f"{k[0]}|{k[1]}": v for k, v in core.MC_SECOND_ARG.items()},
            "player_cmds": sorted(core.MC_PLAYER_ARG_CMDS),
            "cmd_desc": core.MC_CMD_DESC,
            "radmin_url": core.RADMIN_URL,
            "client_username": self.user_cfg.get("client_username", ""),
            "client_mem_gb": int(self.user_cfg.get("client_mem_gb", 0) or 0),
            "client_mem_auto_gb": self.memory_advice("")["client"],
            "system_ram_gb": round(get_total_ram_gb(), 1),
            "client_auto_join": bool(self.user_cfg.get("client_auto_join", True)),
            "client_version": self.user_cfg.get("client_version", ""),
            "download_source": self.user_cfg.get("download_source", "auto"),
            "radmin_room_name": self.user_cfg.get("radmin_room_name", ""),
            "radmin_room_pwd": self.user_cfg.get("radmin_room_pwd", ""),
        }

    def update_preferences(self, enabled, skip):
        changes = dict(auto_update=bool(enabled), skip_version=str(skip))
        try:
            core.save_user_config({**self.user_cfg, **changes})
        except OSError as exc:
            return {"ok": False, "error": f"未能保存设置：{exc}"}
        self.user_cfg.update(changes)
        return {"ok": True}

    def check_update(self):
        if not self._update_lock.acquire(False):
            return {"ok": False, "error": "正在处理更新，请稍候"}
        try:
            self._release = features.check_release(APP_VERSION)
            return self._release
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception:
            return {"ok": False, "error": "暂时无法连接 GitHub，可稍后重试"}
        finally:
            self._update_lock.release()

    def get_update_progress(self) -> dict:
        return dict(self._update_progress)

    def cancel_update_download(self) -> dict:
        if not self._downloading_update:
            return {"ok": False, "error": "当前没有正在进行的更新下载"}
        self._update_cancel.set()
        return {"ok": True}

    def download_update(self, tag):
        with self._state_lock:
            if self._exiting or not self._update_lock.acquire(False):
                return {"ok": False, "error": "正在处理更新或退出，请稍候"}
            self._downloading_update = True
            self._update_cancel.clear()
            self._update_progress = {"downloading": True, "pct": 0.0, "done_mb": 0.0, "total_mb": 0.0}
        try:
            if not self._release or self._release["latest"] != tag or not self._release["ready"]:
                return {"ok": False, "error": "请重新检查版本"}
            folder = Path.home() / "Downloads" / "MC-Quick-Server"
            total_mb = round(float(self._release.get("size", 0)) / 1048576, 2)
            self._update_progress["total_mb"] = total_mb

            def _prog(pct: float, done: int, total: int) -> None:
                self._update_progress = {
                    "downloading": True,
                    "pct": pct,
                    "done_mb": round(done / 1048576, 2),
                    "total_mb": round(total / 1048576, 2),
                }

            path = features.download_release(self._release, folder, progress=_prog, cancel_event=self._update_cancel)
            self._update_progress = {"downloading": False, "pct": 100.0, "done_mb": total_mb, "total_mb": total_mb}
            try:
                os.startfile(str(path.parent))
            except OSError:
                pass
            return {"ok": True, "path": str(path)}
        except Exception as exc:
            if self._update_cancel.is_set():
                return {"ok": False, "cancelled": True, "error": "已取消更新下载"}
            return {"ok": False, "error": f"下载失败，当前版本不受影响。{exc}"}
        finally:
            self._downloading_update = False
            self._update_progress["downloading"] = False
            self._update_cancel.clear()
            self._update_lock.release()

    def disk_info(self):
        folder = self.data_dir
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        try:
            return {"ok": True, "free": round(shutil.disk_usage(folder).free / features.GIB, 2)}
        except OSError:
            return {"ok": False}

    @serialized
    def clear_download_cache(self):
        if not self._can_switch_root() or self._exiting:
            return {"ok": False, "error": "请在服务器、客户端和下载任务结束后再清理"}
        roots = [(self.runtime_root, r"jre_\d+_win_x64\.zip\.part\.\d+")]
        roots.extend((Path(m["path"]), r"server\.jar\.part(?:\.\d+)?") for m in self.instance_metas.values())
        count = size = failed = 0
        def remove(path, root):
            nonlocal count, size, failed
            try:
                if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
                    return
                length = path.stat().st_size
                path.unlink()
                count += 1
                size += length
            except OSError:
                failed += 1
        for root, pattern in roots:
            for path in root.glob("*.part*"):
                if re.fullmatch(pattern, path.name):
                    remove(path, root)
        for path in self.runtime_root.glob(".mc-jre-*/java.zip.part"):
            remove(path, self.runtime_root)
        for sub in ("versions", "libraries", "assets"):
            root = self.data_dir / ".minecraft" / sub
            for path in root.rglob("*.part.*"):
                if re.search(r"\.part\.\d+$", path.name):
                    remove(path, root)
        return {"ok": True, "count": count, "mb": round(size / 1048576, 2), "failed": failed}

    def open_releases(self):
        return {"ok": webbrowser.open(features.RELEASES)}

    @serialized
    def memory_advice(self, version=""):
        reserved = 0
        running = False
        for key, runtime in self.instances.items():
            if not (runtime.busy or runtime.is_running()):
                continue
            running = True
            limit = self.instance_metas.get(key, {}).get("mem_gb", 0)
            if runtime.proc:
                try:
                    limit -= features.psutil.Process(runtime.proc.pid).memory_info().rss / features.GIB
                except (features.psutil.Error, OSError):
                    pass
            reserved += max(0, limit)
        client_active = self.client.busy or self.client.is_running()
        if client_active:
            remaining = self._client_limit
            if self.client.proc:
                try:
                    remaining -= features.psutil.Process(self.client.proc.pid).memory_info().rss / features.GIB
                except (features.psutil.Error, OSError):
                    pass
            reserved += max(0, remaining)
        return features.memory_plan(version, reserved, running, client_active)

    def server_metrics(self):
        with self._state_lock:
            key = self.active_key
            rt = self.instances.get(key)
            if not rt or key not in self.instance_metas:
                return {"key": ""}
            meta = self.instance_metas[key]
            pid = rt.proc.pid if rt.is_running() else None
            count = len(rt.online_players)
        try:
            world = storage.world_path(rt.server_dir)
        except (ValueError, OSError):
            world = rt.server_dir / ".invalid-level-name"
        result = rt.monitor.sample(pid, world)
        props = core.read_server_properties(rt.server_dir / "server.properties")
        result.update(key=key, pid=pid, players=count, maximum=props["max_players"],
                      heap=meta.get("mem_gb", 4), ready=bool(pid and "done" in rt.alerted))
        return result

    def sample_tps(self, key):
        rt = self.instances.get(key)
        if not rt or not rt.is_running() or "done" not in rt.alerted:
            return {"ok": False, "error": "请等待服务器启动完成"}
        if not rt.tps_lock.acquire(False):
            return {"ok": False, "error": "正在采样"}
        proc = rt.proc

        def query():
            if rt.proc is not proc:
                raise ValueError("计数已重置，请重新测量")
            with rt.lock:
                cursor = rt.log_total
            rt.write_stdin("time query gametime\n")
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and rt.proc is proc and rt.is_running():
                for row in rt.logs_since(cursor)[0]:
                    match = re.search(r"(?:^|: )The time is (\d+)\s*$", row["t"])
                    if match:
                        return int(match[1]), time.monotonic()
                time.sleep(.025)
            raise ValueError("未收到游戏刻计数，服务器可能已暂停或不支持此指令")

        try:
            first, start = query()
            time.sleep(5)
            last, end = query()
            if last < first or rt.proc is not proc:
                raise ValueError("计数已重置，请重新测量")
            return {"ok": True, "tps": round((last - first) / (end - start), 2), "pid": proc.pid}
        except (OSError, ValueError, RuntimeError, AttributeError) as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            rt.tps_lock.release()

    def validate_address(self, address):
        try:
            host, port = parse_address(address)
            return {"ok": True, "address": f"[{host}]:{port}" if ":" in host else f"{host}:{port}"}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

    def diagnose_join(self, address, version, username):
        items = []

        def add(status, title, detail, hint=""):
            items.append(dict(status=status, title=title, detail=detail, hint=hint))

        user = str(username or "").strip()
        if not is_valid_username(user):
            add("warn", "角色名", "请填写 3～16 位英文、数字或下划线")
        try:
            host, port = parse_address(address)
        except ValueError:
            add("err", "联机地址", "请填写主机地址和正确端口，例如 127.0.0.1:25565")
            return {"items": items}
        local = host in ("127.0.0.1", "localhost", "::1", self.lan_ip, self.radmin_ip)
        names = set()
        rt = None
        if local:
            with self._state_lock:
                rt = next((self.instances[k] for k, m in self.instance_metas.items()
                           if m.get("port") == port and self.instances[k].is_running()), None)
                if rt:
                    ready = "done" in rt.alerted
                    names = set(rt.online_players)
                    add("ok" if ready else "warn", "本机服务器", "已开服" if ready else "仍在启动，请等待开服成功")
                    if not self.instance_metas[rt.key].get("offline_mode", True):
                        add("warn", "账号验证", "该服务器要求正版验证，请用已登录的正版客户端加入")
        if host.startswith("26.") and not local:
            vpn, _, _ = core.detect_radmin_and_lan_ips()
            add("ok" if vpn else "warn", "Radmin VPN", f"本机地址 {vpn}" if vpn else "未检测到运行中的 VPN，请确认已加入房主的房间")
        try:
            info = mc_status_ping(host, port, timeout=3)
            actual = str((info.get("version") or {}).get("name") or "")
            players = info.get("players") or {}
            sample = players.get("sample") or []
            names.update(p.get("name", "") for p in sample if isinstance(p, dict))
            online_n = players.get("online")
            max_n = players.get("max")
            add("ok", "Minecraft 状态握手", f"{host}:{port} · {info['_latency_ms']} ms · 在线 {online_n if isinstance(online_n, int) else '?'}/{max_n if isinstance(max_n, int) else '?'}")
            same = actual and actual == version
            add("ok" if same else "warn", "版本对比", f"服务器 {actual or '未知'}，游戏 {version or '未选择'}",
                "" if same else "请在启动游戏页选择与服务器一致的原版版本")
            if isinstance(max_n, int) and isinstance(online_n, int) and max_n > 0 and online_n >= max_n:
                add("warn", "人数上限", "当前服务器已满")
        except Exception:
            add("err", "Minecraft 状态握手", "未收到有效状态回复", "请核对地址、端口、房主防火墙和开服状态。服务器也可能关闭了状态查询")
        if is_valid_username(user):
            duplicate = user.lower() in {n.lower() for n in names if isinstance(n, str)}
            add("err" if duplicate else "ok" if local and rt else "warn", "角色名检查",
                "已有同名玩家在线，请更换角色名" if duplicate else
                "本机在线列表未发现重名" if local and rt else "可见玩家中未发现重名，远端可能隐藏或只返回部分名单")
        return {"items": items}

    @serialized
    def set_download_source(self, mode: str) -> dict:
        m = mode if mode in ("auto", "mirror", "official") else "auto"
        self.user_cfg["download_source"] = m
        self.manifest_versions = mc_manifest.cached(m)
        self.version_map = {v["id"]: v for v in self.manifest_versions}
        self.manifest_revision += 1
        try:
            core.save_user_config(self.user_cfg)
        except Exception:
            pass
        label = {
            "auto": "自动推荐（双源并发 + 自适应下载）",
            "mirror": "仅国内镜像（BMCLAPI）",
            "official": "仅官方源（Mojang）",
        }[m]
        self._log(f"[设置] 已切换下载源为：{label}")
        self.refresh_versions()
        return {"ok": True, "mode": m}

    def save_room_memo(self, room_name: str, room_pwd: str) -> dict:
        self.user_cfg["radmin_room_name"] = (room_name or "").strip()
        self.user_cfg["radmin_room_pwd"] = (room_pwd or "").strip()
        try:
            core.save_user_config(self.user_cfg)
        except Exception:
            pass
        return {"ok": True}

    def run_network_diagnose(self) -> dict:
        """一键联机体检：检查 Radmin VPN / 防火墙 / 本机与联机端口"""
        import socket
        meta = self.instance_metas.get(self.active_key, {})
        port = int(meta.get("port", 25565) or 25565)
        a_r, c_r, lan = core.detect_radmin_and_lan_ips()
        fw_ok = core.check_firewall_rule(port)
        items = []

        # 1. Radmin VPN 检测
        if a_r:
            items.append({
                "status": "ok",
                "title": "Radmin VPN 联机状态",
                "detail": f"已连接并正常运行（联机 IP：{a_r}）",
                "hint": "把此 IP 和房间名/密码发给朋友即可。",
            })
        else:
            extra = f"（检测到历史 IP {c_r}，但客户端当前未打开）" if c_r else ""
            items.append({
                "status": "warn",
                "title": "Radmin VPN 联机状态",
                "detail": f"未检测到正在运行的 Radmin VPN{extra}",
                "hint": "异地联机请先点「安装 / 打开 Radmin VPN」并加入同一房间。",
            })

        # 2. 防火墙放行检测
        if fw_ok:
            items.append({
                "status": "ok",
                "title": f"Windows 防火墙（TCP {port}）",
                "detail": "已添加入站放行规则，允许朋友连接。",
                "hint": "",
            })
        else:
            items.append({
                "status": "err",
                "title": f"Windows 防火墙（TCP {port}）",
                "detail": "尚未放行该端口，朋友很可能连接超时。",
                "hint": "点击上方「一键放行防火墙」，在系统弹窗点「是」。",
            })

        # 3. 本机服务器端口检测
        local_ok = False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1.2):
                local_ok = True
        except Exception:
            local_ok = False

        if local_ok:
            items.append({
                "status": "ok",
                "title": f"本机服务器端口（127.0.0.1:{port}）",
                "detail": "TCP 端口正在监听，游戏状态请看下方握手结果。",
                "hint": "",
            })
        else:
            items.append({
                "status": "warn",
                "title": f"本机服务器端口（127.0.0.1:{port}）",
                "detail": "当前未检测到运行中的服务器。",
                "hint": "请先在左侧「控制台」点击「一键启动服务器」并等待开服成功。",
            })

        # 4. Radmin IP 端口可达性检测
        if a_r and local_ok:
            r_ok = False
            try:
                with socket.create_connection((a_r, port), timeout=1.5):
                    r_ok = True
            except Exception:
                r_ok = False
            if r_ok:
                items.append({
                    "status": "ok",
                    "title": f"虚拟局域网地址（{a_r}:{port}）",
                    "detail": "本机可访问此地址，朋友仍需在自己的电脑上测试。",
                    "hint": "",
                })
            else:
                items.append({
                    "status": "err",
                    "title": f"虚拟局域网地址（{a_r}:{port}）",
                    "detail": "本机已开服但无法通过 Radmin IP 连通。",
                    "hint": "请检查防火墙放行规则或杀毒软件是否拦截了 Java。",
                })

        checks = self.diagnose_join(f"127.0.0.1:{port}", meta.get("version", ""), self.user_cfg.get("client_username", ""))
        items.extend(checks["items"])
        return {"ok": True, "port": port, "items": items}

    def _can_switch_root(self):
        return not (self.client.busy or self.client.is_running()
                    or any(rt.occupied() for rt in self.instances.values()))

    @serialized
    def confirm_setup_dir(self, path_str: str) -> dict:
        if self._exiting or not self._can_switch_root():
            return {"ok": False, "error": "请先关闭游戏和服务器，等待部署、备份或回档完成后再更换目录"}
        raw = (path_str or "").strip()
        picked = Path(raw) if raw else core.default_recommended_data_dir()
        try:
            data_dir, server_root = core.normalize_data_and_server_root(picked)
            data_dir.mkdir(parents=True, exist_ok=True)
            server_root.mkdir(parents=True, exist_ok=True)
            config = dict(self.user_cfg, data_dir=str(data_dir), agreed_disclaimer=True, last_instance="")
            core.save_user_config(config)
            self.user_cfg = config
            self.instances.clear()
            self.active_key = ""
            self.clear_custom_paths()
            self.data_dir = data_dir
            self.server_root = server_root
            self.runtime_root = data_dir / "runtime"
            self.needs_setup = False
            self._reload_instances(select_first=True)
            self._log(f"[成功] 已设置并记住数据位置：{self.server_root}")
            return {"ok": True, "data_dir": str(self.data_dir), "server_root": str(self.server_root)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def pick_folder(self, current: str = "") -> str:
        if not self._window:
            return ""
        start = current if current and Path(current).exists() else str(self.data_dir)
        res = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=start)
        if res and len(res) > 0:
            return str(res[0])
        return ""

    def pick_jar(self) -> dict:
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            file_types=("JAR 文件 (*.jar)", "所有文件 (*.*)"),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        f = str(res[0])
        is_client = ".minecraft" in f.lower() and "versions" in f.lower()
        self.custom_target = self.active_key
        self.custom_jar = f
        self._log(f"已指定本地核心：{f}")
        return {"ok": True, "path": f, "name": Path(f).name, "is_client_warn": is_client}

    def pick_java(self) -> dict:
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            file_types=("Java (java.exe)", "所有文件 (*.*)"),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        f = str(res[0])
        ver = core.parse_java_major(Path(f))
        self.custom_java = f
        self._log(f"已指定本地 Java {ver or '?'}：{f}")
        return {"ok": True, "path": f, "version": ver}

    def clear_custom_paths(self) -> dict:
        self.custom_target = ""
        self.custom_jar = ""
        self.custom_java = ""
        return {"ok": True}

    @serialized
    def get_state(self, since_log_idx: int = 0) -> dict:
        metas_out = []
        running_keys = []
        for k, meta in list(self.instance_metas.items()):
            rt = self.instances.get(k)
            is_run = bool(rt and rt.is_running())
            if is_run:
                running_keys.append(k)
            metas_out.append({
                "key": k,
                "name": meta.get("name", k),
                "version": meta.get("version", ""),
                "mem_gb": storage.number(meta.get("mem_gb"), 4, 1, 64),
                "auto_mem": bool(meta.get("auto_mem")),
                "port": storage.number(meta.get("port"), 25565, 1, 65535),
                "offline_mode": bool(meta.get("offline_mode", True)),
                "running": is_run,
                "custom_core": bool(meta.get("custom_core")),
                "deploying": bool(rt and rt.busy),
                "busy": bool(rt and (rt.busy or rt.restoring or rt.backing_up)),
                "player_count": len(rt.online_players) if rt else 0,
            })

        active_rt = self.instances.get(self.active_key)
        if active_rt:
            logs_slice, total_logs = active_rt.logs_since(since_log_idx)
            online = sorted(active_rt.online_players)
            pct = active_rt.progress_pct
            ptext = active_rt.progress_text
            active_running = active_rt.is_running()
            active_busy = active_rt.busy or active_rt.restoring or active_rt.backing_up
        else:
            with self.global_lock:
                total_logs = self.global_total
                pending = total_logs - since_log_idx
                logs_slice = self.global_logs[-pending:] if pending > 0 else []
            online = []
            pct = 0.0
            ptext = "就绪"
            active_running = False
            active_busy = False

        active_meta = self.instance_metas.get(self.active_key, {})
        cur_port = storage.number(active_meta.get("port"), 25565, 1, 65535)

        return {
            "active_key": self.active_key,
            "active_running": active_running,
            "whitelist_ready": bool(active_running and active_rt and "done" in active_rt.alerted),
            "whitelist_notice": bool(active_running and active_rt and active_rt.whitelist_notice),
            "active_busy": active_busy,
            "backup_revision": active_rt.backup_revision if active_rt else 0,
            "backup_status": active_rt.backup_status if active_rt else "",
            "deploying": bool(active_rt and active_rt.busy),
            "stopping": bool(active_rt and active_rt.stopping),
            "running_keys": running_keys,
            "instances": metas_out,
            "suggest_port": self._cached_port(),
            "online_players": online,
            "logs": logs_slice,
            "log_total": total_logs,
            "progress_pct": pct,
            "progress_text": ptext,
            "loading_versions": self.loading_versions,
            "versions_count": len(self.manifest_versions),
            "manifest_revision": self.manifest_revision,
            "radmin_ip": self.radmin_ip,
            "cached_radmin_ip": self.cached_radmin_ip,
            "lan_ip": self.lan_ip,
            "fw_ok": self.fw_status.get(cur_port, False),
            "cur_port": cur_port,
            "data_dir": str(self.data_dir),
            "server_root": str(self.server_root),
            "custom_jar": self.custom_jar,
            "custom_java": self.custom_java,
            "crash_diag": active_rt.crash_diag if active_rt else None,
        }

    def get_versions(self, include_snapshots: bool = False) -> list[str]:
        return [
            v["id"] for v in self.manifest_versions
            if include_snapshots or v.get("type") == "release"
        ]

    @serialized
    def refresh_versions(self) -> dict:
        if self.loading_versions:
            return {"ok": True, "loading": True}
        self.loading_versions = True
        mode = self.user_cfg.get("download_source", "auto")
        if mode == "mirror":
            sources = [(core.BMCLAPI_MANIFEST, "BMCLAPI 国内镜像")]
            self._log("正在拉取 MC 原版版本列表（仅国内 BMCLAPI 镜像）...")
        elif mode == "official":
            sources = [(core.MOJANG_MANIFEST, "Mojang 官方源")]
            self._log("正在拉取 MC 原版版本列表（仅 Mojang 官方源）...")
        else:
            sources = [
                (core.BMCLAPI_MANIFEST, "BMCLAPI 国内镜像"),
                (core.MOJANG_MANIFEST, "Mojang 官方源"),
            ]
            self._log("正在拉取 MC 原版版本列表（双源自动择优）...")

        def worker():
            try:
                versions, name = mc_manifest.fetch(mode, sources)
                with self._state_lock:
                    if mode == self.user_cfg.get("download_source", "auto"):
                        self.version_map = {v["id"]: v for v in versions}
                        self.manifest_versions = versions
                        self.manifest_revision += 1
                        self._log(f"[成功] 版本列表加载成功（{name}，共 {len(versions)} 个版本）")
            except Exception as exc:
                self._log(f"[提醒] {exc}")
            finally:
                with self._state_lock:
                    self.loading_versions = False
                    if mode != self.user_cfg.get("download_source", "auto") and not self._exiting:
                        self.refresh_versions()

        try:
            threading.Thread(target=worker, daemon=True).start()
        except Exception as exc:
            self.loading_versions = False
            return {"ok": False, "error": str(exc)}
        return {"ok": True}

    @serialized
    def select_instance(self, key: str) -> dict:
        if key in self.instance_metas:
            self.active_key = key
            meta = self.instance_metas[key]
            self.refresh_network(int(meta.get("port", 25565)))
            return {"ok": True, "meta": {k: v for k, v in meta.items() if k != "path"}}
        return {"ok": False}

    def refresh_network(self, port: int = 25565) -> dict:
        p = _safe_int(port, 25565, 1, 65535)
        with self._net_lock:
            if self._net_busy:
                self._pending_net_port = p
                return {"ok": True}
            self._net_busy = True

        def worker(initial_port: int):
            cur_p = initial_port
            try:
                while True:
                    a_r, c_r, lan = core.detect_radmin_and_lan_ips()
                    fw = core.check_firewall_rule(cur_p)
                    self.radmin_ip = a_r
                    self.cached_radmin_ip = c_r
                    self.lan_ip = lan
                    self.fw_status[cur_p] = fw
                    with self._net_lock:
                        nxt = self._pending_net_port
                        self._pending_net_port = None
                        if nxt is None:
                            self._net_busy = False
                            return
                        cur_p = nxt
            except Exception:
                with self._net_lock:
                    self._net_busy = False

        threading.Thread(target=worker, args=(p,), daemon=True).start()
        return {"ok": True}

    def allow_firewall(self, port: int = 25565) -> dict:
        p = _safe_int(port, 25565, 1, 65535)

        def worker():
            try:
                core.add_firewall_rule_elevated(p)
                self._log(f"[成功] 已放行 Windows 防火墙 TCP {p}")
            except Exception as e:
                self._log(f"[提示] 防火墙放行未完成：{e}")
            self.refresh_network(p)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def open_or_download_radmin(self) -> dict:
        prog_dirs = [
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            os.environ.get("ProgramFiles", r"C:\Program Files"),
        ]
        for base in prog_dirs:
            if not base:
                continue
            exe = Path(base) / "Radmin VPN" / "RvRvpnGui.exe"
            if exe.is_file():
                try:
                    os.startfile(str(exe))
                    self._log(f"[成功] 已启动本机 Radmin VPN：{exe}")
                    return {"ok": True, "mode": "installed", "name": exe.name}
                except Exception as e:
                    self._log(f"[提示] 启动已安装的 Radmin VPN 失败：{e}")
        installers = sorted(self.base_dir.glob("Radmin_VPN*.exe"), reverse=True)
        if installers:
            try:
                os.startfile(str(installers[0]))
                self._log(f"[成功] 正在启动本地官方安装包：{installers[0].name}")
                return {"ok": True, "mode": "local", "name": installers[0].name}
            except Exception as e:
                self._log(f"[提示] 启动本地安装包失败：{e}")
        webbrowser.open(core.RADMIN_URL)
        return {"ok": True, "mode": "web"}

    @serialized
    def create_server_only(self, cfg: dict) -> dict:
        if self._exiting or self.cancel_event.is_set():
            return {"ok": False, "error": "正在安全退出或取消部署，请稍后再试"}
        """仅创建服务器存档配置与文件夹，不立即下载/启动"""
        ver_id = str(cfg.get("version", "")).strip()
        raw_name = str(cfg.get("name", "")).strip() or (f"vanilla_{ver_id}" if ver_id else "vanilla_custom")
        port = _safe_int(cfg.get("port"), 25565, 1, 65535)
        auto_mem = bool(cfg.get("auto_mem")) or cfg.get("mem_gb") in (0, "0", "", None)
        mem_gb = self.memory_advice(ver_id)["server"] if auto_mem else _safe_int(cfg.get("mem_gb"), 4, 1, 64)
        offline_mode = bool(cfg.get("offline_mode", True))
        if not ver_id:
            return {"ok": False, "error": "请先选择 MC 原版版本号"}
        folder = core.sanitize_instance_name(raw_name)
        sdir = self.server_root / folder
        if folder in self.instance_metas or sdir.exists():
            return {"ok": False, "error": f"存档「{raw_name}」已存在，请换个名称或直接在列表中启动"}
        sdir.mkdir(parents=True, exist_ok=True)
        meta = {
            "name": raw_name,
            "folder": folder,
            "version": ver_id,
            "mem_gb": mem_gb,
            "auto_mem": auto_mem,
            "port": port,
            "offline_mode": offline_mode,
        }
        core.write_instance_meta(sdir, meta)
        meta["path"] = sdir
        self.instance_metas[folder] = meta
        self._port_suggestion = (0, 25565)
        self._get_rt(folder, sdir)
        if self.custom_jar and not self.custom_target:
            self.custom_target = folder
        self.active_key = folder
        self._log(f"[成功] 已创建存档「{raw_name}」（{ver_id} | 端口 {port}），需要时点【一键启动服务器】即可。", key=folder)
        return {"ok": True, "key": folder}

    @staticmethod
    def _retire_core(sdir):
        archive = sdir / "backups" / "cores" / (uuid.uuid4().hex + ".jar")
        archive.parent.mkdir(parents=True, exist_ok=True)
        (sdir / "server.jar").rename(archive)
        return archive

    @serialized
    def update_instance_config(self, cfg: dict) -> dict:
        if self._exiting:
            return {"ok": False, "error": "正在安全退出，请稍后再试"}
        if not isinstance(cfg, dict):
            return {"ok": False, "error": "配置格式无效"}
        key = str(cfg.get("key", "")).strip()
        if not key or key not in self.instance_metas:
            return {"ok": False, "error": "存档不存在，请刷新列表"}
        meta = dict(self.instance_metas[key])
        sdir = Path(meta.get("path") or (self.server_root / key))
        rt = self._get_rt(key, sdir)
        if rt.occupied():
            return {"ok": False, "error": "请先安全关服并等待后台任务完成后再修改配置"}
        port = _safe_int(cfg.get("port"), int(meta.get("port", 25565) or 25565), 1, 65535)
        for other_k, other_rt in self.instances.items():
            if other_k != key and other_rt.occupied():
                other_p = int(self.instance_metas.get(other_k, {}).get("port", 25565) or 25565)
                if other_p == port:
                    return {"ok": False, "error": f"存档「{other_k}」正在占用端口 {port}，请换一个端口。"}
        raw_name = str(cfg.get("name", "")).strip() or str(meta.get("name", key))
        ver_id = str(meta.get("version") or cfg.get("version") or "").strip()
        if not meta.get("version") and ver_id:
            if not re.fullmatch(r"[a-zA-Z0-9._+-]{1,64}", ver_id):
                return {"ok": False, "error": "版本号格式无效"}
            meta["version"] = ver_id
        raw_mem = _safe_int(cfg.get("mem_gb"), 0, 0, 64)
        auto_mem = bool(cfg.get("auto_mem")) or raw_mem == 0
        mem_gb = self.memory_advice(ver_id)["server"] if auto_mem else max(1, raw_mem)
        offline_mode = bool(cfg.get("offline_mode", meta.get("offline_mode", True)))
        meta.update({
            "name": raw_name,
            "mem_gb": mem_gb,
            "auto_mem": auto_mem,
            "port": port,
            "offline_mode": offline_mode,
        })
        retired = None
        if cfg.get("use_official") and meta.get("custom_core"):
            if not ver_id:
                return {"ok": False, "error": "请先填写官方版本号"}
            if (sdir / "server.jar").exists():
                retired = self._retire_core(sdir)
            meta["custom_core"] = False
            meta.pop("verified_server", None)
        try:
            self._save_settings(key, meta, None, existing_only=True)
        except Exception:
            if retired:
                retired.rename(sdir / "server.jar")
            raise
        if cfg.get("use_official") and self.custom_target == key:
            self.custom_target = self.custom_jar = ""
        if key == self.active_key:
            self.refresh_network(port)
        mem_label = f"自动({mem_gb}G)" if auto_mem else f"{mem_gb}G"
        mode_label = "支持离线" if offline_mode else "正版验证"
        self._log(f"[设置] 已更新存档配置：{raw_name}（内存={mem_label} / 端口={port} / {mode_label}）", key=key)
        return {"ok": True, "key": key, "meta": {k: v for k, v in meta.items() if k != "path"}}

    @serialized
    def start_server(self, cfg: dict) -> dict:
        if self._exiting or self.cancel_event.is_set():
            return {"ok": False, "error": "正在安全退出或取消部署，请稍后再试"}
        ver_id = str(cfg.get("version", "")).strip()
        raw_name = str(cfg.get("name", "")).strip() or (f"vanilla_{ver_id}" if ver_id else "vanilla_custom")
        port = _safe_int(cfg.get("port"), 25565, 1, 65535)
        auto_mem = bool(cfg.get("auto_mem")) or cfg.get("mem_gb") in (0, "0", "", None)
        mem_gb = self.memory_advice(ver_id)["server"] if auto_mem else _safe_int(cfg.get("mem_gb"), 4, 1, 64)
        offline_mode = bool(cfg.get("offline_mode", True))
        agree_eula = bool(cfg.get("eula", True))

        if not agree_eula:
            return {"ok": False, "error": "必须同意 Minecraft EULA 协议才能启动服务器。"}
        if not ver_id and not (self.custom_jar and (not cfg.get("key") or cfg.get("key") == self.custom_target)) and not self.instance_metas.get(cfg.get("key"), {}).get("custom_core"):
            return {"ok": False, "error": "请在存档配置中填写 MC 版本，或手动指定本地 server.jar。"}

        folder = core.sanitize_instance_name(raw_name)
        sdir = self.server_root / folder

        # Existing instances must be explicitly identified by the caller.
        existing_key = cfg.get("key")
        if existing_key:
            if existing_key not in self.instance_metas:
                return {"ok": False, "error": "存档不存在，请刷新列表"}
            folder = existing_key
            sdir = Path(self.instance_metas[folder]["path"])
        elif folder in self.instance_metas or sdir.exists():
            return {"ok": False, "error": "存档名称已存在，请换名或从列表启动已有存档"}

        # 端口冲突检查
        for other_k, other_rt in self.instances.items():
            if other_k != folder and (other_rt.busy or other_rt.proc is not None or other_rt.restoring):
                other_p = int(self.instance_metas.get(other_k, {}).get("port", 25565))
                if other_p == port:
                    return {
                        "ok": False,
                        "error": f"存档「{other_k}」正在占用端口 {port}，请改为 {self._suggest_free_port()}。",
                    }

        # 未下载过且清单还在拉取中 -> 友好提醒
        if not self.custom_jar and not (sdir / "server.jar").exists():
            if ver_id not in self.version_map and self.loading_versions:
                return {"ok": False, "error": "正在拉取版本镜像清单，请稍等 2～3 秒后再点启动！"}

        rt = self._get_rt(folder, sdir)
        if rt.occupied():
            return {"ok": False, "error": f"存档「{raw_name}」正在运行或部署中。"}

        existing_meta = self.instance_metas.get(folder, {})
        storage.world_path(sdir)
        selected = self.custom_jar if (folder == self.custom_target or not self.custom_target) else ""
        if selected and (sdir / "server.jar").exists() and Path(selected).resolve() != (sdir / "server.jar").resolve():
            if not cfg.get("confirm_core"):
                return {"ok": False, "confirm_core": True, "error": "将备份原核心并换用 " + selected}
        if existing_meta.get("custom_core") and not selected and not (sdir / "server.jar").is_file():
            return {"ok": False, "error": "本地核心缺失，请重新选择核心或切换为官方核心"}
        meta = dict(existing_meta)
        meta.update({
            "name": raw_name,
            "folder": folder,
            "version": ver_id,
            "mem_gb": mem_gb,
            "auto_mem": auto_mem,
            "port": port,
            "offline_mode": offline_mode,
        })
        core.write_instance_meta(sdir, {k: v for k, v in meta.items() if k != "path"})
        meta["path"] = sdir
        self.instance_metas[folder] = meta
        self._port_suggestion = (0, 25565)
        self.active_key = folder
        # Never silently overwrite a different existing server with a previously selected JAR.
        rt.deploy_jar = selected or (str(sdir / "server.jar") if meta.get("custom_core") else "")
        rt.deploy_cancel.clear()
        rt.stopping = False
        if self.custom_jar and not rt.deploy_jar:
            self._log("[提示] 手动核心属于其他存档，本次不使用。", key=folder)
        if selected:
            self.custom_target = folder
        rt.deploy_java = self.custom_java
        rt.whitelist_notice = False
        rt.alerted.clear()
        rt.online_players.clear()
        rt.crash_diag = None
        rt.busy = True
        rt.progress_pct = 2.0
        rt.progress_text = "准备部署..."

        try:
            threading.Thread(
                target=self._deploy_worker,
                args=(folder, ver_id, sdir, port, mem_gb, offline_mode),
                daemon=True,
            ).start()
        except Exception as exc:
            rt.busy = False
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "key": folder}

    def _deploy_worker(self, key: str, ver_id: str, sdir: Path, port: int, mem_gb: int, offline_mode: bool) -> None:
        rt = self._get_rt(key, sdir)
        log_k = lambda m: self._log(m, key=key)
        prog_cb = lambda pct, txt: setattr(rt, "progress_pct", pct) or setattr(rt, "progress_text", txt)
        try:
            sdir.mkdir(parents=True, exist_ok=True)
            jar_path = sdir / "server.jar"
            required_java = core.guess_required_java_major(ver_id) if ver_id else 21

            if self.cancel_event.is_set() or rt.deploy_cancel.is_set():
                raise RuntimeError("已取消部署")
            if rt.deploy_jar:
                src = Path(rt.deploy_jar)
                if not src.exists():
                    raise RuntimeError("手动选择的 server.jar 不存在")
                previous = None
                changed_core = src.resolve() != jar_path.resolve()
                if changed_core:
                    with tempfile.TemporaryDirectory(dir=sdir) as tmp:
                        staged = Path(tmp) / "server.jar"
                        shutil.copy2(src, staged)
                        if rt.deploy_cancel.is_set():
                            raise RuntimeError("已取消部署")
                        previous = storage.replace_core(staged, jar_path)
                with self._state_lock:
                    meta = dict(self.instance_metas[key], custom_core=True)
                    meta.pop("verified_server", None)
                    try:
                        self._save_meta(key, meta)
                    except Exception:
                        if previous:
                            previous.replace(jar_path)
                        elif changed_core:
                            jar_path.unlink(missing_ok=True)
                        raise
                    if self.custom_target == key and self.custom_jar == rt.deploy_jar:
                        self.custom_jar = self.custom_target = ""
                log_k(f"已使用本地核心：{src.name}")
                if ver_id in self.version_map:
                    try:
                        vmeta = self._fetch_vjson(self.version_map[ver_id]["url"])
                        required_java = int(vmeta.get("javaVersion", {}).get("majorVersion", required_java))
                    except Exception:
                        pass
            else:
                v_entry = self.version_map.get(ver_id)
                verified = self.instance_metas[key].get("verified_server") or {}
                local_hash = None
                if jar_path.is_file() and verified.get("version") == ver_id and verified.get("java") and verified.get("sha1"):
                    local_hash = core.sha1_of_file(jar_path).lower()
                    if local_hash == verified["sha1"]:
                        v_entry = None
                if not v_entry:
                    if jar_path.exists():
                        log_k("正在检查本地 server.jar。")
                        cached = self.instance_metas[key].get("verified_server") or {}
                        if cached:
                            if cached.get("version") != ver_id or (local_hash or core.sha1_of_file(jar_path).lower()) != cached.get("sha1"):
                                raise RuntimeError("本地服务端版本或文件校验不匹配，请刷新版本清单")
                            required_java = int(cached.get("java") or required_java)
                        else:
                            required_java = core.guess_required_java_major(ver_id)
                    elif self.loading_versions:
                        raise RuntimeError("正在拉取版本镜像清单，请稍等 2～3 秒再点启动。")
                    else:
                        raise RuntimeError(f"未在版本清单中找到 {ver_id}，请先刷新版本列表。")
                else:
                    log_k(f"正在获取 {ver_id} 版本信息...")
                    offline = False
                    try:
                        vmeta = self._fetch_vjson(v_entry["url"])
                    except Exception:
                        cached = self.instance_metas[key].get("verified_server") or {}
                        if (not jar_path.is_file() or cached.get("version") != ver_id
                                or core.sha1_of_file(jar_path).lower() != cached.get("sha1")):
                            raise
                        log_k("[提示] 网络不可用，已校验并复用本地服务端")
                        offline = True
                        vmeta = {"javaVersion": {"majorVersion": cached["java"]},
                                 "downloads": {"server": {"sha1": cached["sha1"]}}}
                    required_java = int(vmeta.get("javaVersion", {}).get("majorVersion", 21))
                    sdl = vmeta.get("downloads", {}).get("server", {})
                    s_url, s_sha1 = sdl.get("url"), sdl.get("sha1")
                    if not offline and not s_url:
                        raise RuntimeError(f"版本 {ver_id} 没有官方服务端下载信息")
                    need_dl = not offline and not (jar_path.exists() and s_sha1 and core.sha1_of_file(jar_path).lower() == s_sha1.lower())
                    if need_dl:
                        all_urls = core.mirror_mojang_url(s_url)
                        dmode = self.user_cfg.get("download_source", "auto")
                        if dmode == "official":
                            urls = [s_url]
                        elif dmode == "mirror":
                            urls = [u for u in all_urls if "mojang.com" not in u] or all_urls
                        else:
                            urls = all_urls
                        log_k(f"准备下载 {ver_id} 服务端（需 Java {required_java}）...")
                        core.download_file_with_fallback(urls, jar_path, prog_cb, log_k, expected_sha1=s_sha1, stop_flag=rt.deploy_cancel)
                    else:
                        log_k(f"本地已存在完整 {ver_id} 的 server.jar，跳过下载。")

                    if not offline and s_sha1:
                        with self._state_lock:
                            meta = dict(self.instance_metas[key], custom_core=False)
                            meta["verified_server"] = dict(version=ver_id, java=required_java, sha1=s_sha1.lower())
                            self._save_meta(key, meta)

            if rt.deploy_cancel.is_set():
                raise RuntimeError("已取消部署")
            # Java 环境（严格精确匹配）
            java_exe: Path | None = None
            if rt.deploy_java and Path(rt.deploy_java).exists():
                java_exe = Path(rt.deploy_java)
                log_k(f"使用手动指定的 Java：{java_exe}")
            else:
                javas = core.find_local_javas(self.runtime_root)
                java_exe = core.pick_best_java(javas, required_java)
                if java_exe:
                    log_k(f"[成功] 已复用精确匹配的 Java {required_java}：{java_exe}")
                else:
                    log_k(f"未检测到 Java {required_java}，正在自动下载便携版 JRE...")
                    java_exe = core.install_java(self.runtime_root, required_java, prog_cb, log_k, rt.deploy_cancel)

            java_exe = core.java_binary(java_exe)
            if self.cancel_event.is_set() or rt.deploy_cancel.is_set():
                raise RuntimeError("退出期间已取消部署")
            core.write_eula(sdir)
            extra_props = self.instance_metas.get(key, {}).get("props")
            core.update_server_properties(
                sdir / "server.properties",
                port=port,
                online_mode=not offline_mode,
                extra_props=extra_props if isinstance(extra_props, dict) else None,
            )
            core.write_start_bat(sdir, java_exe, "server.jar", mem_gb)
            log_k(f"已配置：eula=true | 端口={port} | 正版验证={'关闭(支持离线)' if offline_mode else '开启'}")

            prog_cb(100.0, f"正在启动 {key}...")
            cmd = [str(java_exe), "-Xms1G", f"-Xmx{mem_gb}G", "-jar", "server.jar", "nogui"]
            with self._state_lock:
                if self._exiting or self.cancel_event.is_set() or rt.deploy_cancel.is_set():
                    raise RuntimeError("退出期间已取消开服")
                rt.proc = subprocess.Popen(
                    cmd,
                    cwd=str(sdir),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                rt.busy = False
            try:
                self.refresh_network(port)
            except Exception as exc:
                log_k(f"[提醒] 网络检测失败：{exc}")
            assert rt.proc.stdout is not None
            for line in rt.proc.stdout:
                try:
                    self._log_raw(line, key)
                except Exception as exc:
                    log_k(f"[提醒] 日志解析失败：{exc}")
            rc = rt.proc.wait()
            log_k(f"服务器已停止（退出码：{rc}）")
            rt.progress_pct = 0.0
            rt.progress_text = "已停止"
        except Exception as e:
            if rt.deploy_cancel.is_set():
                rt.progress_pct = 0
                rt.progress_text = "已取消部署"
                log_k("[提示] 已取消部署")
                return
            err_msg = str(e)
            diag = self._match_crash_text(err_msg)
            if diag:
                self._set_crash_diag(rt, diag, key)
            else:
                log_k(f"[错误] {err_msg}")
            rt.progress_pct = 0.0
            rt.progress_text = "出错"
        finally:
            with self._state_lock:
                rt.online_players.clear()
                rt.proc = None
                rt.stopping = False
                rt.busy = False
                if not self._exiting and not any(x.busy for x in self.instances.values()):
                    self.cancel_event.clear()

    def _fetch_vjson(self, url: str) -> dict:
        """并发竞速拉取版本详情 JSON，谁先返回就用谁（避免卡在失效镜像等 12~24 秒）"""
        import concurrent.futures

        all_urls = core.mirror_mojang_url(url)
        dmode = self.user_cfg.get("download_source", "auto")
        if dmode == "official":
            candidates = [url]
        elif dmode == "mirror":
            candidates = [u for u in all_urls if "mojang.com" not in u] or all_urls
        else:
            candidates = all_urls
        if len(candidates) == 1:
            return core.http_get_json(candidates[0], timeout=10)  # type: ignore[return-value]
        last_err = None
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(candidates))
        try:
            futs = [pool.submit(core.http_get_json, u, 8) for u in candidates]
            for fut in concurrent.futures.as_completed(futs):
                try:
                    data = fut.result()
                    if isinstance(data, dict):
                        return data
                except Exception as e:
                    last_err = e
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        raise RuntimeError(f"获取版本详情失败：{last_err}")

    @serialized
    def cancel_deploy(self, key=""):
        rt = self.instances.get(key or self.active_key)
        if not rt or not rt.busy:
            return {"ok": False, "error": "部署已结束，请检查服务器状态"}
        rt.deploy_cancel.set()
        rt.progress_text = "正在取消部署…"
        return {"ok": True}

    def stop_server(self, key: str = "") -> dict:
        target = key or self.active_key
        rt = self.instances.get(target)
        if not rt or not rt.is_running() or not rt.proc or not rt.proc.stdin:
            return {"ok": False, "error": "该服务器当前未运行"}
        try:
            rt.write_stdin("stop\n")
            rt.stopping = True
            self._log("[关服] 正在发送安全关服指令 stop ...", key=target)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def stop_all_servers(self) -> dict:
        cnt = 0
        for _k, rt in list(self.instances.items()):
            if rt.busy:
                rt.deploy_cancel.set()
            if rt.is_running() and rt.proc and rt.proc.stdin:
                try:
                    rt.write_stdin("stop\n")
                    rt.stopping = True
                    cnt += 1
                except Exception:
                    pass
        return {"ok": True, "count": cnt}

    def shutdown_gracefully(self, max_wait: float = 45.0) -> bool:
        """Do not release the window until deployment and Java readers have ended."""
        with self._shutdown_lock:
            with self._state_lock:
                if self._shutting_down:
                    return True
                if (self.client.busy or self._downloading_update
                        or any(rt.backing_up or rt.restoring for rt in self.instances.values())):
                    return False
                self._exiting = True
                self.cancel_event.set()
                self.stop_all_servers()
            deadline = time.monotonic() + max_wait
            while True:
                with self._state_lock:
                    if not any(rt.occupied() for rt in self.instances.values()):
                        self._shutting_down = True
                        return True
                    if time.monotonic() >= deadline:
                        self._exiting = False
                        if not any(rt.busy for rt in self.instances.values()):
                            self.cancel_event.clear()
                        return False
                time.sleep(.15)

    def send_command(self, raw_cmd: str) -> dict:
        cmd = (raw_cmd or "").strip().lstrip("/").strip()
        if not cmd:
            return {"ok": False}
        rt = self.instances.get(self.active_key)
        if not rt or not rt.is_running() or not rt.proc or not rt.proc.stdin:
            self._log("[提示] 当前服务器未运行，无法发送指令。")
            return {"ok": False, "error": "当前服务器未运行"}
        try:
            rt.write_stdin(cmd + "\n")
            self._log(f"> {cmd}", key=self.active_key)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @serialized
    def delete_instance(self, key: str) -> dict:
        if key not in self.instance_metas:
            return {"ok": False, "error": "存档不存在"}
        rt = self.instances.get(key)
        if rt and rt.occupied():
            return {"ok": False, "error": "运行、部署、备份或回档期间不能删除存档"}
        meta = self.instance_metas[key]
        target = Path(meta["path"]).resolve()
        if target.parent != self.server_root.resolve() or not target.exists():
            return {"ok": False, "error": "路径校验未通过，已取消删除"}
        try:
            archive = None
            backups = target / "backups"
            for old in target.glob("world_backup_*"):
                if old.is_dir() and not old.is_symlink() and not old.is_junction() and (old / "level.dat").is_file():
                    storage.archive(old, self._backup_path(target, "pre_import"))
            if backups.exists():
                archive = self.data_dir / "backups" / f"{key}_{uuid.uuid4().hex}"
                archive.parent.mkdir(parents=True, exist_ok=True)
                backups.rename(archive)
                self._log(f"[备份] 已保留至 {archive}")
            shutil.rmtree(target)
            if self.custom_target == key:
                self.custom_target = self.custom_jar = ""
            self.instances.pop(key, None)
            self.instance_metas.pop(key, None)
            if self.active_key == key:
                self.active_key = ""
            self._reload_instances(select_first=True)
            self._log(f"[成功] 已删除存档：{meta.get('name', key)}")
            return {"ok": True, "archive": str(archive) if archive else ""}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _save_settings(self, key, meta, extra, existing_only=False):
        # Publish the in-memory snapshot only after both disk writes succeed.
        path = Path(meta["path"]) / "server.properties"
        previous = path.read_bytes() if path.exists() else None
        if existing_only and previous is None:
            return self._save_meta(key, meta)
        core.update_server_properties(path, port=meta["port"], online_mode=not meta["offline_mode"],
                                      extra_props=extra)
        try:
            self._save_meta(key, meta)
        except Exception:
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                with tempfile.TemporaryDirectory(dir=path.parent) as temp:
                    rollback = Path(temp) / path.name
                    rollback.write_bytes(previous)
                    rollback.replace(path)
            raise

    def _save_meta(self, key: str, meta: dict) -> None:
        sdir = Path(meta.get("path") or (self.server_root / key))
        sdir.mkdir(parents=True, exist_ok=True)
        clean = {k: v for k, v in meta.items() if k != "path"}
        core.write_instance_meta(sdir, clean)
        meta["path"] = sdir
        self.instance_metas[key] = meta
        self._port_suggestion = (0, 25565)

    @staticmethod
    def _whitelist_status(rt):
        path = rt.server_dir / "whitelist.json"
        names = []
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
                if not isinstance(data, list):
                    raise ValueError()
                names = [row["name"] for row in data if isinstance(row, dict) and isinstance(row.get("name"), str)]
            except (OSError, ValueError):
                names = None
        return {"enabled": core.whitelist_setting(rt.server_dir / "server.properties"),
                "names": names, "ready": rt.is_running() and "done" in rt.alerted}

    @serialized
    def whitelist_action(self, key, action, name=""):
        rt = self.instances.get(key)
        if not rt or key != self.active_key or key not in self.instance_metas:
            return {"ok": False, "error": "当前存档已变化，请刷新后再操作"}
        if action not in ("on", "off", "add", "remove"):
            return {"ok": False, "error": "不支持的操作"}
        player = action in ("add", "remove")
        if player and not re.fullmatch(r"[A-Za-z0-9_]{3,16}", name):
            return {"ok": False, "error": "请输入 3～16 位英文、数字或下划线角色名"}
        if self._exiting or rt.busy or rt.restoring or rt.backing_up:
            return {"ok": False, "error": "请等待当前任务完成后再操作"}
        offline = bool(self.instance_metas[key].get("offline_mode", True))
        reload_cursor = None
        try:
            if rt.proc is None and not player:
                core.set_whitelist_setting(rt.server_dir / "server.properties", action == "on")
            else:
                if not rt.is_running() or "done" not in rt.alerted or not rt.proc.stdin:
                    return {"ok": False, "error": "请等待服务器启动完成后再操作"}
                if offline and player:
                    core.edit_offline_whitelist(rt.server_dir / "whitelist.json", name, action == "add")
                    reload_cursor = rt.log_total
                    command = "whitelist reload"
                else:
                    command = "whitelist " + action + ((" " + name) if player else "")
                rt.write_stdin(command + "\n")
                self._log("> " + command, key=key)
            deadline = time.monotonic() + 2.5
            while True:
                status = self._whitelist_status(rt)
                if player:
                    entries = status["names"]
                    present = name in (entries or []) if offline else name.lower() in [n.lower() for n in entries or []]
                    matched = entries is not None and present == (action == "add")
                    if reload_cursor is not None:
                        replies = rt.logs_since(reload_cursor)[0]
                        matched = matched and any("reloaded the whitelist" in line["t"].lower()
                                                  or "reloaded the white-list" in line["t"].lower()
                                                  for line in replies)
                else:
                    matched = status["enabled"] is (action == "on")
                if matched:
                    if action == "off" or action == "add":
                        rt.whitelist_notice = False
                    return {"ok": True, "status": status}
                if time.monotonic() >= deadline or not rt.is_running():
                    return {"ok": False, "error": "未确认修改，请查看控制台回复并刷新名单"}
                time.sleep(.1)
        except (OSError, ValueError, RuntimeError) as exc:
            return {"ok": False, "error": f"白名单操作失败：{exc}"}

    @serialized
    def get_instance_settings(self, key: str = "") -> dict:
        target = key or self.active_key
        meta = dict(self.instance_metas.get(target) or {})
        if not meta:
            return {"ok": False, "error": "请先选择或创建一个服务器存档", "rule_defs": core.GAMERULE_DEFS}
        sdir = Path(meta.get("path") or (self.server_root / target))
        disk_props = core.read_server_properties(sdir / "server.properties")
        saved_props = meta.get("props") if isinstance(meta.get("props"), dict) else {}
        merged_props = dict(disk_props)
        for k, v in saved_props.items():
            if k in merged_props:
                merged_props[k] = v
        rt = self.instances.get(target)
        return {
            "ok": True,
            "key": target,
            "name": meta.get("name", target),
            "version": str(meta.get("version", "")),
            "running": bool(rt and rt.is_running()),
            "whitelist": self._whitelist_status(rt) if rt else None,
            "world_name": storage.world_path(sdir).name,
            "rule_defs": core.GAMERULE_DEFS,
            "gamerules": dict(meta.get("gamerules") or {}),
            "props": merged_props,
            "auto_backup_mins": int(meta.get("auto_backup_mins", 0) or 0),
            "backup_keep_count": max(1, int(meta.get("backup_keep_count", 5) or 5)),
        }

    @serialized
    def apply_gamerule(self, rule_key: str, value: bool, key: str = "") -> dict:
        target = key or self.active_key
        meta = dict(self.instance_metas.get(target) or {})
        if not meta:
            return {"ok": False, "error": "请先选中一个存档"}
        val = bool(value)
        rules = dict(meta.get("gamerules") or {})
        rules[str(rule_key)] = val
        meta["gamerules"] = rules
        if rule_key == "pvp":
            props = dict(meta.get("props") or {})
            props["pvp"] = val
            meta["props"] = props
            self._save_settings(target, meta, {"pvp": val})
        else:
            self._save_meta(target, meta)
        ver = str(meta.get("version", ""))
        cmd = core.format_gamerule_command(str(rule_key), val, ver)
        rt = self.instances.get(target)
        rdef = next((d for d in core.GAMERULE_DEFS if d["key"] == rule_key), None)
        label = rdef["label"] if rdef else rule_key
        if rt and rt.is_running() and rt.proc and rt.proc.stdin:
            if not cmd:
                return {
                    "ok": True,
                    "live": False,
                    "message": f"已保存「{label}」，当前版本（{ver or '未知'}）会在重启后按 server.properties 生效",
                }
            try:
                rt.write_stdin(cmd + "\n")
                self._log(f"[规则] 已实时切换「{label}」→ {'开启' if val else '关闭'}（{cmd}）", key=target)
                return {"ok": True, "live": True, "cmd": cmd}
            except Exception as e:
                return {"ok": False, "error": f"指令发送失败：{e}"}
        return {"ok": True, "live": False, "cmd": cmd or ""}

    def quick_env_action(self, action: str, key: str = "") -> dict:
        target = key or self.active_key
        rt = self.instances.get(target)
        if not rt or not rt.is_running() or not rt.proc or not rt.proc.stdin:
            return {"ok": False, "error": "服务器当前未运行，请先启动服务器"}
        cmd_map = {
            "day": ("time set day", "已切换为白天"),
            "night": ("time set night", "已切换为夜晚"),
            "clear": ("weather clear", "已切换为晴天"),
            "rain": ("weather rain", "已切换为下雨"),
            "save": ("save-all flush", "已立即将世界刷盘保存"),
        }
        if action not in cmd_map:
            return {"ok": False, "error": "不支持的快捷指令"}
        cmd, msg = cmd_map[action]
        try:
            rt.write_stdin(cmd + "\n")
            self._log(f"[快捷] {msg}（{cmd}）", key=target)
            return {"ok": True, "message": msg}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @serialized
    def save_server_props(self, props: dict, key: str = "") -> dict:
        target = key or self.active_key
        meta = dict(self.instance_metas.get(target) or {})
        if not meta:
            return {"ok": False, "error": "请先选中一个存档"}
        if not isinstance(props, dict):
            return {"ok": False, "error": "配置格式无效"}
        diff = str(props.get("difficulty", "easy"))
        if diff not in ("peaceful", "easy", "normal", "hard"):
            diff = "easy"
        gm = str(props.get("gamemode", "survival"))
        if gm not in ("survival", "creative", "adventure", "spectator"):
            gm = "survival"
        clean_props = {
            "difficulty": diff,
            "gamemode": gm,
            "pvp": bool(props.get("pvp", True)),
            "max_players": _safe_int(props.get("max_players"), 20, 1, 100),
            "view_distance": _safe_int(props.get("view_distance"), 10, 4, 32),
            "simulation_distance": _safe_int(props.get("simulation_distance"), 10, 4, 32),
            "allow_flight": bool(props.get("allow_flight", False)),
            "spawn_protection": _safe_int(props.get("spawn_protection"), 16, 0, 64),
            "pause_when_empty": _safe_int(props.get("pause_when_empty"), 0, 0, 3600),
            "motd": str(props.get("motd", "A Minecraft Server")).strip() or "A Minecraft Server",
        }
        meta["props"] = clean_props
        rules = dict(meta.get("gamerules") or {})
        rules["pvp"] = clean_props["pvp"]
        meta["gamerules"] = rules
        self._save_settings(target, meta, clean_props)
        rt = self.instances.get(target)
        live_applied = False
        if rt and rt.is_running() and rt.proc and rt.proc.stdin:
            cmds = [f"difficulty {diff}", f"defaultgamemode {gm}"]
            pvp_cmd = core.format_gamerule_command("pvp", clean_props["pvp"], str(meta.get("version", "")))
            if pvp_cmd:
                cmds.append(pvp_cmd)
            try:
                rt.write_stdin("\n".join(cmds) + "\n")
                live_applied = True
            except Exception:
                pass
        self._log(
            f"[成功] 已保存服务器配置（难度={diff} / 模式={gm} / 视距={clean_props['view_distance']}）"
            + ("，部分项已实时生效" if live_applied else ""),
            key=target,
        )
        return {"ok": True, "live": live_applied, "props": clean_props}

    def dismiss_crash_diag(self, key: str = "") -> dict:
        target = key or self.active_key
        rt = self.instances.get(target)
        if rt:
            rt.crash_diag = None
        return {"ok": True}

    @serialized
    def apply_crash_fix(self, action: str, key: str = "") -> dict:
        target = key or self.active_key
        meta = dict(self.instance_metas.get(target) or {})
        if not meta:
            return {"ok": False, "error": "未找到当前存档"}
        rt = self._get_rt(target, Path(meta["path"]))
        if action == "goto_backups":
            rt.crash_diag = None
            return {"ok": True, "navigate": "rules"}
        if rt.occupied():
            return {"ok": False, "error": "请先安全关服并等待后台任务完成后再执行自动修复"}
        sdir = Path(meta.get("path") or (self.server_root / target))
        note = ""
        if action == "switch_free_port":
            new_port = self._suggest_free_port()
            meta["port"] = new_port
            self._save_meta(target, meta)
            note = f"已自动切换至空闲端口 {new_port}"
        elif action == "auto_fix_java":
            self.custom_java = ""
            note = "已清除手动指定的 Java，恢复自动匹配"
        elif action == "bump_mem":
            max_ram = max(2, min(16, int(get_total_ram_gb() * 0.75)))
            new_mem = min(max_ram, max(2, int(meta.get("mem_gb", 4) or 4) + 2))
            meta["auto_mem"] = False
            meta["mem_gb"] = new_mem
            self._save_meta(target, meta)
            note = f"已将服务器内存调高至 {new_mem} GB"
        elif action == "safe_mem_4g":
            meta["auto_mem"] = False
            meta["mem_gb"] = 4
            self._save_meta(target, meta)
            note = "已将服务器内存调整为稳妥的 4 GB"
        elif action == "fix_eula":
            core.write_eula(sdir)
            note = "已自动写入 eula=true"
        elif action == "unlock_session":
            lock_f = storage.world_path(sdir) / "session.lock"
            if lock_f.exists():
                lock_f.unlink(missing_ok=True)
            note = "已清理残留的 session.lock 锁文件"
        elif action == "redownload_jar":
            if meta.get("custom_core"):
                return {"ok": False, "error": "本地核心已保护，请在配置中手动切换为官方核心"}
            self.custom_jar = ""
            jar_f = sdir / "server.jar"
            if jar_f.exists():
                self._retire_core(sdir)
            note = "已删除损坏核心，正在重新下载"
        elif action == "repair_json_configs":
            import json as _json
            repaired = 0
            for fn in ("usercache.json", "ops.json", "whitelist.json", "banned-players.json", "banned-ips.json"):
                fp = sdir / fn
                if not fp.is_file():
                    continue
                try:
                    _json.loads(fp.read_text(encoding="utf-8-sig"))
                except Exception:
                    try:
                        shutil.copy2(fp, sdir / f"{fn}.bak")
                    except Exception:
                        pass
                    fp.write_text("[]\n", encoding="utf-8")
                    repaired += 1
            note = f"已备份并修复 {repaired} 个损坏的 JSON 配置文件"
        elif action == "disable_watchdog":
            core.update_server_properties(
                sdir / "server.properties",
                port=int(meta.get("port", 25565) or 25565),
                online_mode=not bool(meta.get("offline_mode", True)),
                extra_props={"max-tick-time": "-1"},
            )
            note = "已设置 max-tick-time=-1 关闭卡顿强杀保护"
        elif action == "clear_server_ip":
            core.update_server_properties(
                sdir / "server.properties",
                port=int(meta.get("port", 25565) or 25565),
                online_mode=not bool(meta.get("offline_mode", True)),
                extra_props={"server-ip": ""},
            )
            note = "已清空 server-ip 错误绑定"
        elif action == "clear_custom_jar":
            if meta.get("custom_core"):
                return {"ok": False, "error": "请先在配置中确认切换为官方核心"}
            self.custom_jar = ""
            note = "已清除误选的本地 JAR，恢复自动下载正牌服务端"
        elif action == "switch_source_retry":
            cur = self.user_cfg.get("download_source", "auto")
            nxt = "official" if cur != "official" else "mirror"
            self.set_download_source(nxt)
            note = f"已切换下载源为 {nxt} 并准备重试"
        else:
            return {"ok": False, "error": "未知的修复动作"}

        rt.crash_diag = None
        self._log(f"[自愈] {note}，正在重新启动服务器…", key=target)
        res = self.start_server({
            "key": target,
            "name": meta.get("name", target),
            "version": meta.get("version", ""),
            "port": int(meta.get("port", 25565) or 25565),
            "mem_gb": int(meta.get("mem_gb", 4) or 4),
            "auto_mem": bool(meta.get("auto_mem")),
            "offline_mode": bool(meta.get("offline_mode", True)),
            "eula": True,
        })
        if not res.get("ok"):
            return res
        return {"ok": True, "note": note}

    def _auto_backup_loop(self) -> None:
        while not getattr(self, "_shutting_down", False):
            time.sleep(15.0)
            if getattr(self, "_shutting_down", False):
                break
            self._auto_backup_tick(time.time())

    def _auto_backup_tick(self, now):
        for k, rt in list(self.instances.items()):
            try:
                if not rt.is_running() or "done" not in rt.alerted or rt.backing_up or rt.restoring or rt.stopping:
                    continue
                mins = storage.number(self.instance_metas.get(k, {}).get("auto_backup_mins"), 0, 0, 1440)
                if not mins:
                    continue
                if rt.last_auto_backup_ts <= 0:
                    rt.last_auto_backup_ts = now
                if now - rt.last_auto_backup_ts >= mins * 60:
                    with self._state_lock:
                        if self.instances.get(k) is rt and rt.is_running():
                            result = self._queue_backup(k, "auto_world", True)
                            if not result["ok"]:
                                raise RuntimeError(result["error"])
                            rt.last_auto_backup_ts = now
            except Exception as exc:
                rt.backup_status = f"自动备份失败：{exc}"
                rt.backup_revision += 1
                self._log("[错误] " + rt.backup_status, key=k)

    @staticmethod
    def _archive_world(rt, world, target):
        free = shutil.disk_usage(world).free / 1048576
        def progress(i, count, done, total):
            rt.backup_status = (f"压缩 {world.name} · {i}/{count} 文件 · {done / 1048576:.1f}/{total / 1048576:.1f} MB"
                                f" · {100 * done / max(1, total):.0f}% · 开始时可用 {free:.0f} MB")
        storage.archive(world, target, progress)

    @staticmethod
    def _backup_path(sdir, prefix):
        stamp = time.strftime("%Y%m%d_%H%M%S")
        return sdir / "backups" / f"{prefix}_{stamp}_{uuid.uuid4().hex}.zip"

    def _queue_backup(self, target, prefix, silent):
        rt = self._get_rt(target)
        if self._exiting or rt.backing_up or rt.busy or rt.restoring:
            return {"ok": False, "error": "正在部署、备份或回档，请稍后再试"}
        out = self._backup_path(rt.server_dir, prefix)
        rt.backing_up = True
        rt.backup_status = "正在准备备份…"
        try:
            threading.Thread(target=self._perform_backup, args=(rt, out, silent), daemon=True).start()
            return {"ok": True, "name": out.name}
        except Exception as exc:
            rt.backing_up = False
            rt.backup_status = f"备份失败：{exc}"
            rt.backup_revision += 1
            return {"ok": False, "error": str(exc)}

    def _perform_backup(self, rt, out_zip, silent=False):
        target, sdir = rt.key, rt.server_dir
        meta = self.instance_metas[target]
        bdir = out_zip.parent
        partial = out_zip.with_suffix(".part")
        paused_save = False
        try:
            bdir.mkdir(exist_ok=True)
            world = storage.world_path(sdir)
            if not (world / "level.dat").is_file():
                raise RuntimeError("找不到世界目录中的 level.dat")
            if rt.is_running() and (not rt.proc.stdin or rt.stopping):
                raise RuntimeError("服务器正在关服或无法接收保存指令")
            if rt.is_running() and rt.proc.stdin:
                with rt.lock:
                    log_idx = rt.log_total
                paused_save = True
                rt.write_stdin("save-off\nsave-all flush\n")
                deadline = time.monotonic() + 30
                while not any(self._strip_log_body(x["t"])[0].strip() == "Saved the game" for x in rt.logs_since(log_idx)[0]):
                    if time.monotonic() >= deadline or not rt.is_running():
                        raise RuntimeError("未收到世界保存确认，已取消本次备份")
                    time.sleep(0.1)
            self._archive_world(rt, world, out_zip)
            rt.backup_status = "备份完成 · " + time.strftime("%H:%M:%S")
            if silent:
                keep = storage.number(meta.get("backup_keep_count"), 5, 1, 50)
                autos = sorted(bdir.glob("auto_world_*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
                for old in autos[keep:]:
                    try:
                        old.unlink(missing_ok=True)
                    except OSError:
                        pass
            tag = "[自动备份]" if silent else "[成功]"
            self._log(f"{tag} 备份完成：{out_zip.name}", key=target)
            return out_zip
        except Exception as e:
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
            rt.backup_status = f"备份失败：{e}"
            self._log(f"[错误] 备份失败：{e}", key=target)
            return None
        finally:
            if paused_save and rt and rt.is_running() and rt.proc and rt.proc.stdin:
                try:
                    rt.write_stdin("save-on\n")
                except Exception as exc:
                    self._log(f"[错误] 请手动执行 save-on 恢复自动保存：{exc}", key=target)
            rt.backing_up = False
            rt.backup_revision += 1

    @serialized
    def backup_world(self, key: str = "") -> dict:
        target = key or self.active_key
        meta = dict(self.instance_metas.get(target) or {})
        if not meta:
            return {"ok": False, "error": "请先选中一个存档"}
        sdir = Path(meta["path"])
        if not (storage.world_path(sdir) / "level.dat").is_file():
            return {"ok": False, "error": "还没有检测到当前世界的 level.dat"}
        return self._queue_backup(target, "world", False)

    @serialized
    def set_backup_policy(self, auto_mins: int, keep_count: int, key: str = "") -> dict:
        target = key or self.active_key
        meta = dict(self.instance_metas.get(target) or {})
        if not meta:
            return {"ok": False, "error": "请先选中一个存档"}
        mins = _safe_int(auto_mins, 0, 0, 1440)
        keep = _safe_int(keep_count, 5, 1, 50)
        meta["auto_backup_mins"] = mins
        meta["backup_keep_count"] = keep
        self._save_meta(target, meta)
        rt = self.instances.get(target)
        if rt:
            rt.last_auto_backup_ts = time.time()
        desc = f"每 {mins} 分钟自动备份，保留最近 {keep} 份" if mins > 0 else "已关闭自动定时备份"
        self._log(f"[备份] 策略已更新：{desc}", key=target)
        return {"ok": True, "auto_backup_mins": mins, "backup_keep_count": keep}

    def list_backups(self, key: str = "") -> dict:
        target = key or self.active_key
        meta = dict(self.instance_metas.get(target) or {})
        if not meta:
            return {"ok": True, "items": []}
        sdir = Path(meta.get("path") or (self.server_root / target))
        bdir = sdir / "backups"
        if not bdir.is_dir():
            return {"ok": True, "items": []}
        items = []
        for zp in sorted(bdir.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True):
            st = zp.stat()
            if zp.name.startswith("auto_world_"):
                kind = "自动"
            elif zp.name.startswith("pre_import_"):
                kind = "导入前"
            elif zp.name.startswith("pre_restore_"):
                kind = "回档前"
            else:
                kind = "手动"
            items.append({
                "name": zp.name,
                "kind": kind,
                "size_mb": round(st.st_size / (1024 * 1024), 2),
                "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
            })
        return {"ok": True, "items": items}

    @serialized
    def delete_backup(self, zip_name: str, key: str = "") -> dict:
        target = key or self.active_key
        meta = dict(self.instance_metas.get(target) or {})
        if not meta:
            return {"ok": False, "error": "未找到当前存档"}
        if self._get_rt(target).restoring:
            return {"ok": False, "error": "回档期间不能删除备份"}
        zn = (zip_name or "").strip()
        if not zn or "/" in zn or "\\" in zn or ".." in zn or not zn.lower().endswith(".zip"):
            return {"ok": False, "error": "无效的备份文件名"}
        sdir = Path(meta.get("path") or (self.server_root / target))
        bdir = (sdir / "backups").resolve()
        zp = (bdir / zn).resolve()
        if zp.parent != bdir or not zp.is_file():
            return {"ok": False, "error": "备份文件不存在"}
        try:
            zp.unlink()
            self._log(f"[备份] 已删除备份：{zn}", key=target)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": f"删除失败：{e}"}

    @serialized
    def restore_backup(self, zip_name: str, key: str = "") -> dict:
        if self._exiting or self.cancel_event.is_set():
            return {"ok": False, "error": "正在安全退出或取消部署，请稍后再试"}
        target = key or self.active_key
        meta = dict(self.instance_metas.get(target) or {})
        if not meta:
            return {"ok": False, "error": "未找到当前存档"}
        zn = (zip_name or "").strip()
        if not zn or "/" in zn or "\\" in zn or ".." in zn or not zn.lower().endswith(".zip"):
            return {"ok": False, "error": "无效的备份文件名"}
        sdir = Path(meta.get("path") or (self.server_root / target))
        bdir = (sdir / "backups").resolve()
        zp = (bdir / zn).resolve()
        if zp.parent != bdir or not zp.is_file():
            return {"ok": False, "error": "未找到该备份文件"}
        rt = self._get_rt(target, sdir)
        if rt.busy or rt.backing_up or rt.restoring:
            return {"ok": False, "error": "当前服务器正在部署、备份或回档"}
        try:
            with zipfile.ZipFile(zp) as zf:
                self._world_prefix(zf)
        except Exception as exc:
            return {"ok": False, "error": f"无效的备份：{exc}"}
        rt.restoring = True
        try:
            threading.Thread(target=self._restore_worker, args=(rt, zp, meta), daemon=True).start()
        except Exception as exc:
            rt.restoring = False
            return {"ok": False, "error": str(exc)}
        return {"ok": True}

    @staticmethod
    def _world_prefix(zf):
        for prefix in ("world/", ""):
            name = prefix + "level.dat"
            if name in zf.namelist() and zf.getinfo(name).file_size:
                return prefix
        raise ValueError("备份缺少有效的 level.dat")

    @staticmethod
    def _stage_world(zp, stage, progress=None):
        with zipfile.ZipFile(zp) as zf:
            prefix = BridgeAPI._world_prefix(zf)
            entries = zf.infolist()
            total = sum(i.file_size for i in entries)
            core.check_space(stage, total)
            done = 0
            for idx, info in enumerate(entries, 1):
                name = info.filename
                if not name.startswith(prefix):
                    raise ValueError("备份包含世界目录外的文件")
                rel = name[len(prefix):]
                if not rel or info.is_dir():
                    continue
                if "\\" in rel or ":" in rel or any(
                    not part or part.endswith((" ", ".")) for part in rel.split("/")
                ):
                    raise ValueError(f"非法存档路径：{name}")
                dest = stage / rel
                if not dest.resolve().is_relative_to(stage.resolve()):
                    raise ValueError("备份路径越界")
                dest.parent.mkdir(exist_ok=True, parents=True)
                with zf.open(info) as src, dest.open("xb") as out:
                    shutil.copyfileobj(src, out)
                done += info.file_size
                if progress:
                    progress(f"解压校验 · {idx}/{len(entries)} 文件 · {done / 1048576:.1f}/{total / 1048576:.1f} MB · {100 * done / max(1, total):.0f}%")
        BridgeAPI._validate_level(stage)

    @staticmethod
    def _validate_level(stage):
        with gzip.open(stage / "level.dat", "rb") as level:
            if level.read(10) != b"\x0a\x00\x00\x0a\x00\x04Data":
                raise ValueError("level.dat 缺少世界 NBT 根标签")
            tail = b""
            while chunk := level.read(65536):
                tail = (tail + chunk)[-2:]
            if tail != b"\x00\x00":
                raise ValueError("level.dat 数据不完整")

    def _restore_worker(self, rt, zp, meta):
        target, sdir = rt.key, rt.server_dir
        restart = False
        rt.backup_status = rt.progress_text = f"正在检查备份 {zp.name}..."
        running = False
        try:
            with tempfile.TemporaryDirectory(dir=sdir, prefix=".restore-") as tmp:
                stage = Path(tmp) / "world"
                stage.mkdir()
                self._stage_world(zp, stage, lambda text: setattr(rt, "backup_status", text))
                world = storage.world_path(sdir)
                if world.exists():
                    pre_need = sum(fp.stat().st_size for fp in world.rglob("*") if fp.is_file() and fp.name.lower() != "session.lock")
                    core.check_space(sdir, pre_need)
                running = rt.is_running()
                if running:
                    self.stop_server(target)
                deadline = time.monotonic() + 30
                while rt.proc is not None:
                    if time.monotonic() > deadline:
                        raise RuntimeError("服务器尚未完全退出，已中止回档")
                    time.sleep(0.1)
                old = sdir / (".previous-" + uuid.uuid4().hex)
                if world.exists():
                    pre = self._backup_path(sdir, "pre_restore")
                    with rt.monitor._scan_lock:
                        self._archive_world(rt, world, pre)
                        world.rename(old)
                try:
                    stage.rename(world)
                except Exception:
                    if old.exists():
                        old.rename(world)
                    raise
                rt.monitor.invalidate()
                if old.exists():
                    try:
                        shutil.rmtree(old)
                    except OSError:
                        self._log(f"[提醒] 旧世界临时副本保留于 {old}", key=target)
                rt.backup_status = rt.progress_text = "回档完成"
                self._log(f"[成功] 已从 {zp.name} 回档", key=target)
                restart = running
        except Exception as exc:
            rt.backup_status = f"回档失败：{exc}"
            rt.progress_text = "回档失败"
            self._log(f"[错误] 回档失败：{exc}", key=target)
            if running and rt.proc is None and world.exists():
                restart = True
        finally:
            with self._state_lock:
                rt.restoring = False
                rt.backup_revision += 1
                if restart and not self._exiting:
                    result = self.start_server({**meta, "key": target, "eula": True})
                    if not result["ok"]:
                        self._log(f"[错误] 自动重启失败：{result['error']}", key=target)

    def open_data_dir(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(self.data_dir))
        return {"ok": True}

    def open_server_dir(self, key: str = "") -> dict:
        target = key or self.active_key
        meta = dict(self.instance_metas.get(target) or {})
        path = Path(meta["path"]) if meta else self.server_root
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))
        return {"ok": True}

    def scan_local_assets(self) -> dict:
        roots, jars = core.auto_scan_mc_assets([self.base_dir, self.data_dir, self.server_root])
        return {
            "roots": [str(p) for p in roots],
            "jars": [str(p) for p in jars],
        }

    @serialized
    def apply_scanned_root(self, path_str: str) -> dict:
        if self._exiting or not self._can_switch_root():
            return {"ok": False, "error": "请先关闭游戏和服务器，等待部署、备份或回档完成后再更换目录"}
        raw = str(path_str or "").strip()
        if not raw or not Path(raw).is_dir():
            return {"ok": False, "error": "目录已不存在，请重新扫描"}
        result = self.confirm_setup_dir(raw)
        if not result["ok"]:
            return result
        sroot = self.server_root
        self._log(f"[成功] 已导入存档目录：{sroot}（原目录文件未被删除）")
        return {"ok": True, "server_root": str(sroot)}

    def use_scanned_jar(self, jar_path: str) -> dict:
        raw = str(jar_path or "").strip()
        if not raw or raw.startswith("\\\\"):
            return {"ok": False, "error": "不支持网络路径或空路径"}
        p = Path(raw)
        if not p.is_file() or p.suffix.lower() != ".jar":
            return {"ok": False, "error": "请选择有效的本地 .jar 服务端文件"}
        self.custom_target = self.active_key
        self.custom_jar = str(p)
        self._log(f"[成功] 已选用服务端核心：{p}")
        return {"ok": True, "name": p.name}
        self._log(f"[成功] 已选用服务端核心：{jar_path}")
        return {"ok": True, "name": Path(jar_path).name}

    def list_local_javas(self) -> list[dict]:
        return [{"version": v, "path": str(p)} for v, p in core.find_local_javas(self.runtime_root)]

    def export_report(self) -> dict:
        try:
            active_rt = self.instances.get(self.active_key)
            meta = self.instance_metas.get(self.active_key, {})
            port = int(meta.get("port", 25565))
            a_r, c_r, lan = core.detect_radmin_and_lan_ips()
            fw_ok = core.check_firewall_rule(port)
            lines = [
                "============================================================",
                f" {APP_NAME} {APP_VERSION} 排错报告",
                f" 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
                "============================================================",
                "",
                "[1. 系统环境]",
                f"系统版本：{platform.platform()}",
                f"数据目录：{self.data_dir}",
                f"存档根目录：{self.server_root}",
                "",
                "[2. 网络与防火墙]",
                f"Radmin VPN 运行中 IP：{a_r or '未运行'}",
                f"Radmin VPN 历史 IP：{c_r or '无'}",
                f"局域网 IP：{lan or '未检测到'}",
                f"当前端口：{port} | 防火墙放行：{'是' if fw_ok else '否'}",
                "",
                "[3. Java 环境]",
            ]
            for v, p in core.find_local_javas(self.runtime_root):
                lines.append(f"  - Java {v}: {p}")
            lines.extend(["", "[4. 当前存档]", f"名称：{meta.get('name', '(无)')} | 版本：{meta.get('version', '?')} | 内存：{meta.get('mem_gb', '?')}G | 端口：{port}"])
            lines.extend(["", "[4.5 内置客户端]"])
            cs = self.client.get_state(0)
            lines.append(f"下载源模式：{self.user_cfg.get('download_source', 'auto')} | 游戏目录：{cs.get('mc_dir', '')}")
            lines.append(f"已安装详情：{cs.get('installed_details', [])}")
            for cl in cs.get("logs", [])[-40:]:
                lines.append("  " + cl.get("t", ""))
            lines.extend(["", "[5. 最近控制台日志]"])
            if active_rt and active_rt.logs:
                lines.extend([x["t"] for x in active_rt.logs[-200:]])
            else:
                lines.extend([x["t"] for x in self.global_logs[-100:]])

            raw = "\r\n".join(lines) + "\r\n"
            uname = Path.home().name
            if uname:
                raw = re.sub(re.escape(str(Path.home())), r"C:\\Users\\<USER>", raw, flags=re.I)
                raw = re.sub(rf"([A-Za-z]:[\\/]+Users[\\/]+){re.escape(uname)}(?=[\\/]|$|\s)", r"\1<USER>", raw, flags=re.I)

            desktop = Path.home() / "Desktop"
            out_dir = desktop if desktop.exists() else self.data_dir
            out_path = out_dir / f"MC开服排错报告_{time.strftime('%Y%m%d_%H%M%S')}.txt"
            out_path.write_bytes(raw.encode("utf-8"))
            try:
                subprocess.Popen(["explorer", "/select,", str(out_path)])
            except Exception:
                pass
            return {"ok": True, "path": str(out_path)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def open_url(self, url: str) -> dict:
        target = str(url or "").strip()
        parsed = urllib.parse.urlparse(target)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return {"ok": False, "error": "仅支持打开 http 或 https 网页链接"}
        webbrowser.open(target)
        return {"ok": True}

    # ---------------- 内置原版离线客户端 API ----------------
    def refresh_installed(self):
        self.client.invalidate_installed()
        return {"ok": True}

    def get_client_state(self, cursor: int = 0) -> dict:
        return self.client.get_state(cursor)

    @serialized
    def launch_client(
        self,
        version: str,
        username: str,
        mem_gb: int = 0,
        auto_join_addr: str = "",
        auto_join: bool = True,
    ) -> dict:
        if self._exiting or self.cancel_event.is_set():
            return {"ok": False, "error": "正在安全退出或取消部署，请稍后再试"}
        # 记住用户偏好（0 代表自动分配）
        self.user_cfg["client_username"] = (username or "").strip()
        try:
            raw_mem = int(mem_gb)
            self.user_cfg["client_mem_gb"] = 0 if raw_mem <= 0 else max(1, min(32, raw_mem))
        except Exception:
            self.user_cfg["client_mem_gb"] = 0
        self.user_cfg["client_auto_join"] = bool(auto_join)
        self.user_cfg["client_version"] = (version or "").strip()
        try:
            core.save_user_config(self.user_cfg)
        except Exception:
            pass
        actual_mem = self.memory_advice(version)["client"] if self.user_cfg["client_mem_gb"] == 0 else self.user_cfg["client_mem_gb"]
        result = self.client.launch_offline(
            version=version,
            username=username,
            mem_gb=actual_mem,
            auto_join_addr=auto_join_addr if auto_join else "",
            custom_java=self.custom_java,
        )
        if result["ok"]:
            self._client_limit = actual_mem
        return result

    def stop_client(self) -> dict:
        return self.client.stop_client()

    def cancel_client_download(self) -> dict:
        return self.client.cancel_download()

    @serialized
    def delete_client_version(self, folder_name: str) -> dict:
        return self.client.delete_installed_version(folder_name)

    def open_client_dir(self) -> dict:
        try:
            d = self.client.mc_dir
            os.startfile(str(d))
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @serialized
    def import_world_save(self, src_path: str = "") -> dict:
        """先在临时目录检查导入世界，再替换已有存档。"""
        if self._exiting or self.cancel_event.is_set():
            return {"ok": False, "error": "正在安全退出或取消部署，请稍后再试"}
        try:
            if not self.active_key or self.active_key not in self.instance_metas:
                return {"ok": False, "error": "请先创建一个服务器存档，再导入世界"}
            rt = self.instances.get(self.active_key)
            if rt and rt.occupied():
                return {"ok": False, "error": "当前服务器正在运行，请先安全关服后再导入世界"}

            if not src_path:
                src_path = self.pick_folder(str(Path.home()))
            if not src_path:
                return {"ok": False, "cancelled": True}

            src = Path(src_path)
            if not src.is_dir():
                return {"ok": False, "error": "所选路径不是有效文件夹"}

            # 定位真正包含 level.dat 的世界目录（兼容解压多套一层文件夹的情况）
            world_src = None
            if (src / "level.dat").is_file():
                world_src = src
            else:
                candidates = [child for child in src.iterdir() if child.is_dir() and (child / "level.dat").is_file()]
                if len(candidates) > 1:
                    return {"ok": False, "error": "发现多个世界，请直接选择要导入的世界文件夹"}
                world_src = candidates[0] if candidates else None

            if world_src is None:
                return {"ok": False, "error": "所选文件夹里未找到 level.dat（请选择你的单人存档文件夹，例如 .minecraft\\saves\\我的世界）"}

            meta = self.instance_metas[self.active_key]
            srv_dir = Path(meta.get("path") or (self.server_root / self.active_key))
            srv_dir.mkdir(parents=True, exist_ok=True)
            dst_world = storage.world_path(srv_dir)

            src_real, dst_real = world_src.resolve(), dst_world.resolve()
            if src_real.is_relative_to(dst_real) or dst_real.is_relative_to(src_real):
                return {"ok": False, "error": "导入源与当前世界目录重叠，请选择其他存档"}
            backup_name = ""
            with tempfile.TemporaryDirectory(dir=srv_dir, prefix=".import-") as temp:
                stage = Path(temp) / "world"
                core.check_space(srv_dir, sum(p.stat().st_size for p in world_src.rglob("*") if p.is_file()))
                shutil.copytree(world_src, stage, ignore=shutil.ignore_patterns("session.lock"))
                self._validate_level(stage)
                if dst_world.exists():
                    pre = self._backup_path(srv_dir, "pre_import")
                    backup_name = pre.name
                    with rt.monitor._scan_lock if rt else threading.Lock():
                        storage.archive(dst_world, pre)
                        dst_world.rename(Path(temp) / "previous")
                try:
                    stage.rename(dst_world)
                except Exception:
                    if backup_name:
                        (Path(temp) / "previous").rename(dst_world)
                    raise
                if rt:
                    rt.monitor.invalidate()
            self._log(f"[成功] 已导入本地世界存档：{world_src.name} → {dst_world}" + (f"（原存档已自动备份为 {backup_name}）" if backup_name else ""))
            return {
                "ok": True,
                "world_name": world_src.name,
                "target": str(dst_world),
                "backup_name": backup_name,
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def set_clipboard(self, text: str) -> dict:
        """原生 Win32 剪贴板写入（无弹窗、支持中文与换行）"""
        try:
            import ctypes
            from ctypes import wintypes

            s = str(text or "")
            data = s.encode("utf-16-le") + b"\x00\x00"
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
            kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
            kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
            kernel32.GlobalLock.restype = wintypes.LPVOID
            kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
            user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
            user32.SetClipboardData.restype = wintypes.HANDLE

            CF_UNICODETEXT = 13
            GMEM_MOVEABLE = 0x0002
            if not user32.OpenClipboard(None):
                return {"ok": False, "error": "剪贴板被占用"}
            try:
                user32.EmptyClipboard()
                h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not h:
                    return {"ok": False, "error": "内存分配失败"}
                ptr = kernel32.GlobalLock(h)
                ctypes.memmove(ptr, data, len(data))
                kernel32.GlobalUnlock(h)
                user32.SetClipboardData(CF_UNICODETEXT, h)
            finally:
                user32.CloseClipboard()
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def get_clipboard(self) -> dict:
        """原生 Win32 剪贴板读取（无弹窗、支持中文与换行）"""
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            user32.GetClipboardData.argtypes = [wintypes.UINT]
            user32.GetClipboardData.restype = wintypes.HANDLE
            kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
            kernel32.GlobalLock.restype = wintypes.LPVOID
            kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]

            CF_UNICODETEXT = 13
            if not user32.OpenClipboard(None):
                return {"ok": False, "text": ""}
            try:
                h = user32.GetClipboardData(CF_UNICODETEXT)
                if not h:
                    return {"ok": True, "text": ""}
                ptr = kernel32.GlobalLock(h)
                try:
                    txt = ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(h)
                return {"ok": True, "text": txt or ""}
            finally:
                user32.CloseClipboard()
        except Exception as e:
            return {"ok": False, "text": "", "error": str(e)}

    def notify_ui_ready(self) -> dict:
        if hasattr(self, "_reveal_fn") and self._reveal_fn:
            self._reveal_fn()
        return {"ok": True}

    def minimize_to_tray(self):
        try:
            import io as _io
            import pystray
            from PIL import Image
            if self._tray is None:
                def restore(icon, item):
                    self._window.show()
                    self._window.restore()
                    icon.visible = False

                def ready(icon):
                    try:
                        icon.visible = True
                        self._window.hide()
                    except Exception:
                        self._window.show()

                def exit_from_tray(icon, item):
                    def _do_exit():
                        try:
                            if self._window:
                                self._window.show()
                                self._window.restore()
                            icon.visible = False
                        except Exception:
                            pass
                        self.win_close()
                    threading.Thread(target=_do_exit, daemon=True).start()

                img = Image.open(_io.BytesIO(self._tray_icon_bytes)) if self._tray_icon_bytes else Image.open(resource_path("ui/app.ico"))
                tray = pystray.Icon("MCQuickServer", img,
                                    f"{APP_NAME} {APP_VERSION}",
                                    pystray.Menu(pystray.MenuItem("打开控制台", restore, default=True),
                                                 pystray.MenuItem("安全关服并退出", exit_from_tray)))
                self._tray = tray

                def _run_tray():
                    try:
                        tray.run(ready)
                    finally:
                        if self._tray is tray:
                            self._tray = None

                threading.Thread(target=_run_tray, daemon=True).start()
            else:
                self._tray.visible = True
                self._window.hide()
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def win_minimize(self) -> dict:
        try:
            if self._window:
                self._window.minimize()
        except Exception:
            pass
        return {"ok": True}

    def win_toggle_maximize(self) -> dict:
        try:
            if self._window:
                if getattr(self, "_is_maximized", False):
                    self._window.restore()
                    self._is_maximized = False
                else:
                    self._window.maximize()
                    self._is_maximized = True
        except Exception:
            pass
        return {"ok": True, "maximized": bool(getattr(self, "_is_maximized", False))}

    def win_close(self) -> dict:
        try:
            if self._window:
                self._window.destroy()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True}


def main() -> None:
    if "--self-check" in sys.argv:
        assert webview is not None, "pywebview unavailable"
        assert resource_path("ui/index.html").is_file(), "ui/index.html missing"
        assert resource_path("ui/app.ico").is_file(), "ui/app.ico missing"
        import pystray  # noqa: F401
        from PIL import Image  # noqa: F401
        print(f"SELF_CHECK_OK {APP_VERSION}")
        return
    guard = features.InstanceGuard(core.user_config_path())
    if not guard.primary:
        return
    splash = AnimatedSplash(APP_NAME, APP_VERSION)
    splash.set_progress(18, "正在读取配置与本地存档…")
    api = BridgeAPI()
    splash.set_progress(38, "正在准备界面资源与缓存…")
    ui_file = resource_path("ui/index.html")
    local_app = os.environ.get("LOCALAPPDATA", str(Path.home()))
    storage_dir = Path(local_app) / "MCQuickServer" / "webview"
    try:
        storage_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        storage_dir = None

    # 计算主屏幕逻辑居中位置（修正 4K 150%/200% DPI 下 GetSystemMetrics 与 pywebview 坐标系不一致的问题）
    def _center_coords(win_w: int, win_h: int) -> tuple[int, int]:
        try:
            import ctypes
            sw = int(ctypes.windll.user32.GetSystemMetrics(0))
            sh = int(ctypes.windll.user32.GetSystemMetrics(1))
            try:
                dpi = int(ctypes.windll.user32.GetDpiForSystem())
            except Exception:
                dpi = 96
            scale = max(1.0, dpi / 96.0)
            # 若屏幕为物理像素（如 4K 3840x2160），换算成与 pywebview 一致的逻辑像素
            log_w = int(round(sw / scale))
            log_h = int(round(sh / scale))
            if log_w > 0 and log_h > 0:
                return max(0, (log_w - win_w) // 2), max(0, (log_h - win_h) // 2)
        except Exception:
            pass
        return 100, 80

    init_w, init_h = 1220, 780
    default = (*_center_coords(init_w, init_h), init_w, init_h)
    init_x, init_y, init_w, init_h = features.window_bounds(api.user_cfg.get("window_bounds"), default)

    splash.set_progress(58, "正在启动桌面界面引擎，请稍候…")
    ui_html = ui_file.read_text(encoding="utf-8")
    win = webview.create_window(
        title=f"{APP_NAME} {APP_VERSION}",
        html=ui_html,
        js_api=api,
        width=init_w,
        height=init_h,
        x=init_x,
        y=init_y,
        min_size=(980, 650),
        background_color="#F4F6FB",
        text_select=True,
        hidden=True,
        frameless=True,
        easy_drag=False,
    )

    revealed = {"done": False}
    reveal_lock = threading.Lock()

    def reveal_window():
        with reveal_lock:
            if revealed["done"]:
                return
            revealed["done"] = True
        try:
            safety_timer.cancel()
        except Exception:
            pass
        try:
            # 1. 先确保进度条真正滑到 100% 并画出来，期间主窗口保持隐藏绝不抢跑
            splash.finish_to_full(wait=1.5)
            # 2. 进度条已显示 100% 后，再在下方显示主窗口让 WebView2 完成首帧绘制
            win.move(init_x, init_y)
            win.show()
            # WinForms removes the native frame after construction; restore the requested size.
            win.resize(init_w, init_h)
        except Exception:
            pass
        time.sleep(0.28)
        splash.finish(wait=0.6)

    api._reveal_fn = reveal_window

    def on_loaded():
        # 等待 JS 渲染完首屏后再通过 notify_ui_ready 显示窗口，杜绝白屏提前弹出
        api.attach_window(win)

    def wake():
        if not api._exiting:
            win.show()
            win.restore()
            if api._tray:
                api._tray.visible = False

    threading.Thread(target=guard.watch, args=(wake,), daemon=True).start()

    def on_closing():
        import ctypes
        message = ctypes.windll.user32.MessageBoxW
        if api._exiting and not api._shutting_down:
            return False
        if not api._shutting_down:
            with api._state_lock:
                active = [rt for rt in api.instances.values() if rt.occupied()]
                writing = any(rt.backing_up or rt.restoring for rt in active)
            if writing or api.client.busy:
                message(None, "备份、回档或客户端下载尚未完成，请稍后再退出。", APP_NAME, 0x10040)
                return False
            if api._downloading_update:
                ans = message(None, "正在下载新版程序，退出将取消本次更新下载。确定退出？", APP_NAME, 0x10124)
                if ans != 6:
                    return False
                api.cancel_update_download()
            if api.client.is_running():
                ans = message(None, "内置客户端游戏仍在运行中，建议先关闭游戏再退出启动器。仍要继续退出？", APP_NAME, 0x10124)
                if ans != 6:
                    return False
            if active:
                answer = message(None, "退出将取消正在部署的任务，并保存和关闭所有运行中的服务器。确定退出？",
                                 APP_NAME, 0x10124)
                if answer != 6:
                    return False
                def finish():
                    if api.shutdown_gracefully():
                        win.destroy()
                    else:
                        force = message(None, "服务器未能及时响应安全关服，是否强制结束残留进程并退出？", APP_NAME, 0x10124)
                        if force == 6:
                            with api._state_lock:
                                for rt in list(api.instances.values()):
                                    if rt.proc is not None and rt.proc.poll() is None:
                                        try:
                                            rt.proc.kill()
                                        except Exception:
                                            pass
                                api._shutting_down = True
                            win.destroy()
                threading.Thread(target=finish, daemon=True).start()
                return False
            if not api.shutdown_gracefully():
                return False
        try:
            api.user_cfg["last_instance"] = api.active_key
            if not getattr(api, "_is_maximized", False):
                bounds = [win.x, win.y, win.width, win.height]
                if features.window_bounds(bounds, None):
                    api.user_cfg["window_bounds"] = bounds
            core.save_user_config(api.user_cfg)
        except Exception as exc:
            api._log(f"[提醒] 无法保存窗口设置：{exc}")
        if api._tray:
            api._tray.stop()
        return True

    # 极端环境兜底：防止永久停在启动进度窗（不会再提前露出白屏）
    safety_timer = threading.Timer(45.0, reveal_window)
    safety_timer.daemon = True
    safety_timer.start()

    win.events.loaded += on_loaded
    win.events.closing += on_closing
    if storage_dir is not None:
        webview.start(debug=False, private_mode=False, storage_path=str(storage_dir))
    else:
        webview.start(debug=False)


if __name__ == "__main__":
    main()
