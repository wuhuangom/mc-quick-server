# -*- coding: utf-8 -*-
"""
MC 原版一键开服器 v3.0 - 现代桌面版 (pywebview + Edge WebView2)
100% 复用 mc_quick_server.py 已验证的核心后端逻辑，搭配现代多页暗黑前端界面。
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
import zipfile
from pathlib import Path

try:
    import webview
except Exception:
    webview = None

import mc_quick_server as core
from mc_client import ClientManager, get_total_ram_gb, recommended_client_mem_gb

APP_NAME = "MC 原版一键开服器"
APP_VERSION = "v1.2"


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

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def add_log(self, text: str) -> None:
        lvl = classify_log_level(text)
        with self.lock:
            self.logs.append({"t": text, "l": lvl})
            if len(self.logs) > 1000:
                self.logs = self.logs[-1000:]


class BridgeAPI:
    def __init__(self):
        self._window: webview.Window | None = None
        self.base_dir = core.app_base_dir()
        self.user_cfg = core.load_user_config()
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
        self.manifest_versions: list[dict] = []
        self.version_map: dict[str, dict] = {}
        self.loading_versions: bool = False
        self.instances: dict[str, ServerRuntime] = {}
        self.instance_metas: dict[str, dict] = {}
        self.active_key: str = ""
        self.global_logs: list[dict] = []
        self.global_lock = threading.Lock()

        self.radmin_ip: str | None = None
        self.cached_radmin_ip: str | None = None
        self.lan_ip: str | None = None
        self.fw_status: dict[int, bool] = {}

        self.custom_jar: str = ""
        self.custom_java: str = ""
        self.cancel_event = threading.Event()
        self._net_busy = False
        self._shutting_down = False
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
                self.global_logs.append({"t": line, "l": classify_log_level(line)})
                if len(self.global_logs) > 400:
                    self.global_logs = self.global_logs[-400:]

    def _log_raw(self, raw: str, key: str) -> None:
        clean = raw.rstrip("\r\n")
        rt = self.instances.get(key)
        if not rt:
            return
        rt.add_log(clean)
        self._inspect_players(clean, rt)
        self._inspect_tips(clean, rt, key)
        self._inspect_errors(clean, rt, key)

    def _inspect_players(self, line: str, rt: ServerRuntime) -> None:
        m_join = re.search(r":\s+([A-Za-z0-9_]{1,32})\s+joined the game", line)
        if m_join:
            rt.online_players.add(m_join.group(1))
            return
        m_left = re.search(r":\s+([A-Za-z0-9_]{1,32})\s+left the game", line)
        if m_left:
            rt.online_players.discard(m_left.group(1))
            return
        m_list = re.search(r"players online:\s*(.*)$", line, flags=re.I)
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
                        rt.proc.stdin.write("\n".join(cmds_to_send) + "\n")
                        rt.proc.stdin.flush()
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

    def _suggest_free_port(self) -> int:
        used = {int(m.get("port", 25565)) for m in self.instance_metas.values()}
        p = 25565
        while p in used and p < 26000:
            p += 1
        return p

    # ---------------- 前端调用 API ----------------
    def get_init_data(self) -> dict:
        return {
            "app_name": APP_NAME,
            "version": APP_VERSION,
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
            "client_mem_auto_gb": recommended_client_mem_gb(),
            "system_ram_gb": round(get_total_ram_gb(), 1),
            "client_auto_join": bool(self.user_cfg.get("client_auto_join", True)),
            "client_version": self.user_cfg.get("client_version", ""),
            "download_source": self.user_cfg.get("download_source", "auto"),
            "radmin_room_name": self.user_cfg.get("radmin_room_name", ""),
            "radmin_room_pwd": self.user_cfg.get("radmin_room_pwd", ""),
        }

    def set_download_source(self, mode: str) -> dict:
        m = mode if mode in ("auto", "mirror", "official") else "auto"
        self.user_cfg["download_source"] = m
        try:
            core.save_user_config(self.user_cfg)
        except Exception:
            pass
        label = {
            "auto": "自动推荐（双源并发测延迟 + 32线程加速）",
            "mirror": "仅国内镜像（BMCLAPI）",
            "official": "仅官方源（Mojang）",
        }[m]
        self._log(f"[设置] 已切换下载源为：{label}")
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
                "detail": "服务器已正常监听，可以进服游玩！",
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
                    "detail": "联机通道畅通，朋友可以直接连接此地址！",
                    "hint": "",
                })
            else:
                items.append({
                    "status": "err",
                    "title": f"虚拟局域网地址（{a_r}:{port}）",
                    "detail": "本机已开服但无法通过 Radmin IP 连通。",
                    "hint": "请检查防火墙放行规则或杀毒软件是否拦截了 Java。",
                })

        return {"ok": True, "port": port, "items": items}

    def confirm_setup_dir(self, path_str: str) -> dict:
        raw = (path_str or "").strip()
        picked = Path(raw) if raw else core.default_recommended_data_dir()
        try:
            data_dir, server_root = core.normalize_data_and_server_root(picked)
            data_dir.mkdir(parents=True, exist_ok=True)
            server_root.mkdir(parents=True, exist_ok=True)
            self.data_dir = data_dir
            self.server_root = server_root
            self.runtime_root = data_dir / "runtime"
            self.user_cfg["data_dir"] = str(data_dir)
            self.user_cfg["agreed_disclaimer"] = True
            core.save_user_config(self.user_cfg)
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
        self.custom_jar = ""
        self.custom_java = ""
        return {"ok": True}

    def get_state(self, since_log_idx: int = 0) -> dict:
        metas_out = []
        running_keys = []
        for k, meta in self.instance_metas.items():
            rt = self.instances.get(k)
            is_run = bool(rt and rt.is_running())
            if is_run:
                running_keys.append(k)
            metas_out.append({
                "key": k,
                "name": meta.get("name", k),
                "version": meta.get("version", ""),
                "mem_gb": int(meta.get("mem_gb", 4)),
                "port": int(meta.get("port", 25565)),
                "offline_mode": bool(meta.get("offline_mode", True)),
                "running": is_run,
                "busy": bool(rt and rt.busy),
                "player_count": len(rt.online_players) if rt else 0,
            })

        active_rt = self.instances.get(self.active_key)
        if active_rt:
            all_logs = active_rt.logs
            logs_slice = all_logs[since_log_idx:] if since_log_idx <= len(all_logs) else all_logs
            total_logs = len(all_logs)
            online = sorted(active_rt.online_players)
            pct = active_rt.progress_pct
            ptext = active_rt.progress_text
            active_running = active_rt.is_running()
            active_busy = active_rt.busy
        else:
            with self.global_lock:
                all_logs = list(self.global_logs)
            logs_slice = all_logs[since_log_idx:] if since_log_idx <= len(all_logs) else all_logs
            total_logs = len(all_logs)
            online = []
            pct = 0.0
            ptext = "就绪"
            active_running = False
            active_busy = False

        active_meta = self.instance_metas.get(self.active_key, {})
        cur_port = int(active_meta.get("port", 25565))

        return {
            "active_key": self.active_key,
            "active_running": active_running,
            "active_busy": active_busy,
            "running_keys": running_keys,
            "instances": metas_out,
            "suggest_port": self._suggest_free_port(),
            "online_players": online,
            "logs": logs_slice,
            "log_total": total_logs,
            "progress_pct": pct,
            "progress_text": ptext,
            "loading_versions": self.loading_versions,
            "versions_count": len(self.manifest_versions),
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
                for url, name in sources:
                    try:
                        data = core.http_get_json(url, timeout=12)
                        vs = data.get("versions", []) if isinstance(data, dict) else []
                        if vs:
                            self.manifest_versions = vs
                            self.version_map = {v["id"]: v for v in vs}
                            self._log(f"[成功] 版本列表加载成功（{name}，共 {len(vs)} 个版本）")
                            return
                    except Exception as e:
                        et = str(e)
                        if any(k in et for k in ("Unterminated string", "Expecting", "JSON")):
                            self._log(f"[提示] {name}响应不完整，正在自动切换备用源...")
                        elif "timed out" in et.lower():
                            self._log(f"[提示] {name}连接超时，正在自动切换备用源...")
                        else:
                            self._log(f"[提示] {name}拉取失败，正在自动切换备用源...")
                self._log("[错误] 无法拉取版本列表，仍可使用已有存档或手动选择本地 server.jar。")
            finally:
                self.loading_versions = False

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def select_instance(self, key: str) -> dict:
        if key in self.instance_metas:
            self.active_key = key
            meta = self.instance_metas[key]
            self.refresh_network(int(meta.get("port", 25565)))
            return {"ok": True, "meta": {k: v for k, v in meta.items() if k != "path"}}
        return {"ok": False}

    def refresh_network(self, port: int = 25565) -> dict:
        if self._net_busy:
            return {"ok": True}
        self._net_busy = True

        def worker():
            try:
                a_r, c_r, lan = core.detect_radmin_and_lan_ips()
                fw = core.check_firewall_rule(int(port))
                self.radmin_ip = a_r
                self.cached_radmin_ip = c_r
                self.lan_ip = lan
                self.fw_status[int(port)] = fw
            finally:
                self._net_busy = False

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def allow_firewall(self, port: int = 25565) -> dict:
        p = int(port)

        def worker():
            try:
                core.add_firewall_rule_elevated(p)
                self._log(f"[成功] 已触发 Windows 防火墙放行 TCP {p}")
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

    def create_server_only(self, cfg: dict) -> dict:
        """仅创建服务器存档配置与文件夹，不立即下载/启动"""
        ver_id = str(cfg.get("version", "")).strip()
        raw_name = str(cfg.get("name", "")).strip() or (f"vanilla_{ver_id}" if ver_id else "vanilla_custom")
        port = max(1, min(65535, int(cfg.get("port", 25565) or 25565)))
        mem_gb = max(1, min(64, int(cfg.get("mem_gb", 4) or 4)))
        offline_mode = bool(cfg.get("offline_mode", True))
        if not ver_id:
            return {"ok": False, "error": "请先选择 MC 原版版本号"}
        folder = core.sanitize_instance_name(raw_name)
        sdir = self.server_root / folder
        if folder in self.instance_metas or (sdir / "mc_instance.json").exists():
            return {"ok": False, "error": f"存档「{raw_name}」已存在，请换个名称或直接在列表中启动"}
        sdir.mkdir(parents=True, exist_ok=True)
        meta = {
            "name": raw_name,
            "folder": folder,
            "version": ver_id,
            "mem_gb": mem_gb,
            "port": port,
            "offline_mode": offline_mode,
        }
        core.write_instance_meta(sdir, meta)
        meta["path"] = sdir
        self.instance_metas[folder] = meta
        self._get_rt(folder, sdir)
        self.active_key = folder
        self._log(f"[成功] 已创建存档「{raw_name}」（{ver_id} | 端口 {port}），需要时点【一键启动服务器】即可。", key=folder)
        return {"ok": True, "key": folder}

    def start_server(self, cfg: dict) -> dict:
        ver_id = str(cfg.get("version", "")).strip()
        raw_name = str(cfg.get("name", "")).strip() or (f"vanilla_{ver_id}" if ver_id else "vanilla_custom")
        port = max(1, min(65535, int(cfg.get("port", 25565) or 25565)))
        mem_gb = max(1, min(64, int(cfg.get("mem_gb", 4) or 4)))
        offline_mode = bool(cfg.get("offline_mode", True))
        agree_eula = bool(cfg.get("eula", True))

        if not agree_eula:
            return {"ok": False, "error": "必须同意 Minecraft EULA 协议才能启动服务器。"}
        if not ver_id and not self.custom_jar:
            return {"ok": False, "error": "请先选择 MC 版本，或手动指定本地 server.jar。"}

        folder = core.sanitize_instance_name(raw_name)
        sdir = self.server_root / folder

        # 端口冲突检查
        for other_k, other_rt in self.instances.items():
            if other_k != folder and other_rt.is_running():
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
        if rt.is_running() or rt.busy:
            return {"ok": False, "error": f"存档「{raw_name}」正在运行或部署中。"}

        existing_meta = self.instance_metas.get(folder, {})
        meta = dict(existing_meta)
        meta.update({
            "name": raw_name,
            "folder": folder,
            "version": ver_id,
            "mem_gb": mem_gb,
            "port": port,
            "offline_mode": offline_mode,
        })
        core.write_instance_meta(sdir, {k: v for k, v in meta.items() if k != "path"})
        meta["path"] = sdir
        self.instance_metas[folder] = meta
        self.active_key = folder
        rt.alerted.clear()
        rt.online_players.clear()
        rt.crash_diag = None
        rt.busy = True
        rt.progress_pct = 2.0
        rt.progress_text = "准备部署..."
        self.cancel_event.clear()

        threading.Thread(
            target=self._deploy_worker,
            args=(folder, ver_id, sdir, port, mem_gb, offline_mode),
            daemon=True,
        ).start()
        return {"ok": True, "key": folder}

    def _deploy_worker(self, key: str, ver_id: str, sdir: Path, port: int, mem_gb: int, offline_mode: bool) -> None:
        rt = self._get_rt(key, sdir)
        log_k = lambda m: self._log(m, key=key)
        prog_cb = lambda pct, txt: setattr(rt, "progress_pct", pct) or setattr(rt, "progress_text", txt)
        try:
            sdir.mkdir(parents=True, exist_ok=True)
            jar_path = sdir / "server.jar"
            required_java = core.guess_required_java_major(ver_id) if ver_id else 21

            if self.custom_jar:
                src = Path(self.custom_jar)
                if not src.exists():
                    raise RuntimeError("手动选择的 server.jar 不存在")
                if src.resolve() != jar_path.resolve():
                    shutil.copy2(src, jar_path)
                log_k(f"已使用本地核心：{src.name}")
                if ver_id in self.version_map:
                    try:
                        vmeta = self._fetch_vjson(self.version_map[ver_id]["url"])
                        required_java = int(vmeta.get("javaVersion", {}).get("majorVersion", required_java))
                    except Exception:
                        pass
            else:
                v_entry = self.version_map.get(ver_id)
                if not v_entry:
                    if jar_path.exists():
                        log_k("版本清单尚未就绪，直接复用本地已有 server.jar 秒启动。")
                        required_java = core.guess_required_java_major(ver_id)
                    elif self.loading_versions:
                        raise RuntimeError("正在拉取版本镜像清单，请稍等 2～3 秒再点启动。")
                    else:
                        raise RuntimeError(f"未在版本清单中找到 {ver_id}，请先刷新版本列表。")
                else:
                    log_k(f"正在获取 {ver_id} 版本信息...")
                    vmeta = self._fetch_vjson(v_entry["url"])
                    required_java = int(vmeta.get("javaVersion", {}).get("majorVersion", 21))
                    sdl = vmeta.get("downloads", {}).get("server", {})
                    s_url, s_sha1 = sdl.get("url"), sdl.get("sha1")
                    if not s_url:
                        raise RuntimeError(f"版本 {ver_id} 没有官方服务端下载信息")
                    need_dl = not (jar_path.exists() and s_sha1 and core.sha1_of_file(jar_path).lower() == s_sha1.lower())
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
                        core.download_file_with_fallback(urls, jar_path, prog_cb, log_k, expected_sha1=s_sha1, stop_flag=self.cancel_event)
                    else:
                        log_k(f"本地已存在完整 {ver_id} 的 server.jar，跳过下载。")

            # Java 环境（严格精确匹配）
            java_exe: Path | None = None
            if self.custom_java and Path(self.custom_java).exists():
                java_exe = Path(self.custom_java)
                log_k(f"使用手动指定的 Java：{java_exe}")
            else:
                javas = core.find_local_javas(self.runtime_root)
                java_exe = core.pick_best_java(javas, required_java)
                if java_exe:
                    log_k(f"[成功] 已复用精确匹配的 Java {required_java}：{java_exe}")
                else:
                    log_k(f"未检测到 Java {required_java}，正在自动下载便携版 JRE...")
                    java_exe = self._download_java(required_java, prog_cb, log_k)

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
            cmd = [str(java_exe), f"-Xms{mem_gb}G", f"-Xmx{mem_gb}G", "-jar", "server.jar", "nogui"]
            rt.busy = False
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
            self.refresh_network(port)
            assert rt.proc.stdout is not None
            for line in rt.proc.stdout:
                self._log_raw(line, key)
            rc = rt.proc.wait()
            log_k(f"服务器已停止（退出码：{rc}）")
            rt.progress_pct = 0.0
            rt.progress_text = "已停止"
        except Exception as e:
            err_msg = str(e)
            diag = self._match_crash_text(err_msg)
            if diag:
                self._set_crash_diag(rt, diag, key)
            else:
                log_k(f"[错误] {err_msg}")
            rt.progress_pct = 0.0
            rt.progress_text = "出错"
        finally:
            rt.busy = False
            rt.proc = None
            rt.online_players.clear()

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

    def _download_java(self, major: int, prog_cb, log_k) -> Path:
        urls = core.resolve_java_download_urls(major, log_k)
        if not urls:
            raise RuntimeError(f"未能获取 Java {major} 下载地址，请检查网络或手动指定本地 java.exe")
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        zpath = self.runtime_root / f"jre_{major}_win_x64.zip"
        tdir = self.runtime_root / f"jre-{major}"
        core.download_file_with_fallback(urls, zpath, prog_cb, log_k, timeout=25, stop_flag=self.cancel_event)
        prog_cb(95.0, f"正在解压 Java {major}...")
        if tdir.exists():
            shutil.rmtree(tdir, ignore_errors=True)
        tdir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zpath, "r") as zf:
            zf.extractall(tdir)
        zpath.unlink(missing_ok=True)
        exes = list(tdir.rglob("bin/java.exe"))
        if not exes:
            raise RuntimeError("解压后的 Java 目录未找到 bin/java.exe")
        log_k(f"[成功] 便携版 Java {major} 已就绪")
        return exes[0]

    def stop_server(self, key: str = "") -> dict:
        target = key or self.active_key
        rt = self.instances.get(target)
        if not rt or not rt.is_running() or not rt.proc or not rt.proc.stdin:
            return {"ok": False, "error": "该服务器当前未运行"}
        try:
            rt.proc.stdin.write("stop\n")
            rt.proc.stdin.flush()
            self._log("[关服] 正在发送安全关服指令 stop ...", key=target)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def stop_all_servers(self) -> dict:
        cnt = 0
        for _k, rt in self.instances.items():
            if rt.is_running() and rt.proc and rt.proc.stdin:
                try:
                    rt.proc.stdin.write("stop\n")
                    rt.proc.stdin.flush()
                    cnt += 1
                except Exception:
                    pass
        return {"ok": True, "count": cnt}

    def shutdown_gracefully(self, max_wait: float = 12.0) -> None:
        """关闭窗口前取消在途下载，并等待所有运行中的服务器完整保存世界后退出"""
        with self._shutdown_lock:
            if self._shutting_down:
                return
            self._shutting_down = True
        self.cancel_event.set()
        running = [rt for rt in self.instances.values() if rt.is_running()]
        if not running:
            return
        self.stop_all_servers()
        deadline = time.time() + max_wait
        while time.time() < deadline:
            if not any(rt.is_running() for rt in running):
                break
            time.sleep(0.15)

    def send_command(self, raw_cmd: str) -> dict:
        cmd = (raw_cmd or "").strip().lstrip("/").strip()
        if not cmd:
            return {"ok": False}
        rt = self.instances.get(self.active_key)
        if not rt or not rt.is_running() or not rt.proc or not rt.proc.stdin:
            self._log("[提示] 当前服务器未运行，无法发送指令。")
            return {"ok": False, "error": "当前服务器未运行"}
        try:
            rt.proc.stdin.write(cmd + "\n")
            rt.proc.stdin.flush()
            self._log(f"> {cmd}", key=self.active_key)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def delete_instance(self, key: str) -> dict:
        if key not in self.instance_metas:
            return {"ok": False, "error": "存档不存在"}
        rt = self.instances.get(key)
        if rt and rt.is_running():
            return {"ok": False, "error": "存档正在运行中，请先安全关服后再删除"}
        meta = self.instance_metas[key]
        target = Path(meta["path"]).resolve()
        if target.parent != self.server_root.resolve() or not target.exists():
            return {"ok": False, "error": "路径校验未通过，已取消删除"}
        try:
            shutil.rmtree(target)
            self.instances.pop(key, None)
            self.instance_metas.pop(key, None)
            if self.active_key == key:
                self.active_key = ""
            self._reload_instances(select_first=True)
            self._log(f"[成功] 已删除存档：{meta.get('name', key)}")
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _save_meta(self, key: str, meta: dict) -> None:
        sdir = Path(meta.get("path") or (self.server_root / key))
        sdir.mkdir(parents=True, exist_ok=True)
        clean = {k: v for k, v in meta.items() if k != "path"}
        core.write_instance_meta(sdir, clean)
        meta["path"] = sdir
        self.instance_metas[key] = meta

    def get_instance_settings(self, key: str = "") -> dict:
        target = key or self.active_key
        meta = self.instance_metas.get(target)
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
            "rule_defs": core.GAMERULE_DEFS,
            "gamerules": dict(meta.get("gamerules") or {}),
            "props": merged_props,
            "auto_backup_mins": int(meta.get("auto_backup_mins", 0) or 0),
            "backup_keep_count": max(1, int(meta.get("backup_keep_count", 5) or 5)),
        }

    def apply_gamerule(self, rule_key: str, value: bool, key: str = "") -> dict:
        target = key or self.active_key
        meta = self.instance_metas.get(target)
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
            sdir = Path(meta.get("path") or (self.server_root / target))
            core.update_server_properties(
                sdir / "server.properties",
                port=int(meta.get("port", 25565) or 25565),
                online_mode=not bool(meta.get("offline_mode", True)),
                extra_props={"pvp": val},
            )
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
                rt.proc.stdin.write(cmd + "\n")
                rt.proc.stdin.flush()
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
            rt.proc.stdin.write(cmd + "\n")
            rt.proc.stdin.flush()
            self._log(f"[快捷] {msg}（{cmd}）", key=target)
            return {"ok": True, "message": msg}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def save_server_props(self, props: dict, key: str = "") -> dict:
        target = key or self.active_key
        meta = self.instance_metas.get(target)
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
            "max_players": max(1, min(100, int(props.get("max_players", 20) or 20))),
            "view_distance": max(4, min(32, int(props.get("view_distance", 10) or 10))),
            "simulation_distance": max(4, min(32, int(props.get("simulation_distance", 10) or 10))),
            "allow_flight": bool(props.get("allow_flight", False)),
            "spawn_protection": max(0, min(64, int(props.get("spawn_protection", 16) if props.get("spawn_protection", 16) != "" else 16))),
            "pause_when_empty": max(0, min(3600, int(props.get("pause_when_empty", 0) or 0))),
            "motd": str(props.get("motd", "A Minecraft Server")).strip() or "A Minecraft Server",
        }
        meta["props"] = clean_props
        rules = dict(meta.get("gamerules") or {})
        rules["pvp"] = clean_props["pvp"]
        meta["gamerules"] = rules
        self._save_meta(target, meta)
        sdir = Path(meta.get("path") or (self.server_root / target))
        core.update_server_properties(
            sdir / "server.properties",
            port=int(meta.get("port", 25565) or 25565),
            online_mode=not bool(meta.get("offline_mode", True)),
            extra_props=clean_props,
        )
        rt = self.instances.get(target)
        live_applied = False
        if rt and rt.is_running() and rt.proc and rt.proc.stdin:
            cmds = [f"difficulty {diff}", f"defaultgamemode {gm}"]
            pvp_cmd = core.format_gamerule_command("pvp", clean_props["pvp"], str(meta.get("version", "")))
            if pvp_cmd:
                cmds.append(pvp_cmd)
            try:
                rt.proc.stdin.write("\n".join(cmds) + "\n")
                rt.proc.stdin.flush()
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

    def apply_crash_fix(self, action: str, key: str = "") -> dict:
        target = key or self.active_key
        meta = self.instance_metas.get(target)
        if not meta:
            return {"ok": False, "error": "未找到当前存档"}
        rt = self._get_rt(target, Path(meta["path"]))
        if action == "goto_backups":
            rt.crash_diag = None
            return {"ok": True, "navigate": "rules"}
        if rt.is_running():
            return {"ok": False, "error": "请先安全关服后再执行自动修复"}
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
            new_mem = min(16, max(2, int(meta.get("mem_gb", 4) or 4) + 2))
            meta["mem_gb"] = new_mem
            self._save_meta(target, meta)
            note = f"已将服务器内存调高至 {new_mem} GB"
        elif action == "safe_mem_4g":
            meta["mem_gb"] = 4
            self._save_meta(target, meta)
            note = "已将服务器内存调整为稳妥的 4 GB"
        elif action == "fix_eula":
            core.write_eula(sdir)
            note = "已自动写入 eula=true"
        elif action == "unlock_session":
            lock_f = sdir / "world" / "session.lock"
            if lock_f.exists():
                lock_f.unlink(missing_ok=True)
            note = "已清理残留的 session.lock 锁文件"
        elif action == "redownload_jar":
            self.custom_jar = ""
            jar_f = sdir / "server.jar"
            if jar_f.exists():
                jar_f.unlink(missing_ok=True)
            note = "已删除损坏核心，正在重新下载"
        elif action == "repair_json_configs":
            import json as _json
            repaired = 0
            for fn in ("usercache.json", "ops.json", "whitelist.json", "banned-players.json", "banned-ips.json"):
                fp = sdir / fn
                if not fp.is_file():
                    continue
                try:
                    _json.loads(fp.read_text(encoding="utf-8", errors="ignore"))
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
            "name": meta.get("name", target),
            "version": meta.get("version", ""),
            "port": int(meta.get("port", 25565) or 25565),
            "mem_gb": int(meta.get("mem_gb", 4) or 4),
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
            now = time.time()
            for k, rt in list(self.instances.items()):
                if not rt.is_running() or "done" not in rt.alerted or rt.backing_up:
                    continue
                meta = self.instance_metas.get(k, {})
                mins = int(meta.get("auto_backup_mins", 0) or 0)
                if mins <= 0:
                    continue
                if rt.last_auto_backup_ts <= 0:
                    rt.last_auto_backup_ts = now
                    continue
                if now - rt.last_auto_backup_ts >= mins * 60:
                    rt.last_auto_backup_ts = now
                    threading.Thread(
                        target=self._perform_backup,
                        args=(k, "auto_world", True),
                        daemon=True,
                    ).start()

    def _perform_backup(self, target: str, prefix: str = "world", silent: bool = False) -> Path | None:
        meta = self.instance_metas.get(target)
        if not meta:
            return None
        sdir = Path(meta.get("path") or (self.server_root / target))
        if not (sdir / "world").exists():
            return None
        rt = self.instances.get(target)
        if rt and rt.backing_up:
            return None
        if rt:
            rt.backing_up = True
        bdir = sdir / "backups"
        bdir.mkdir(exist_ok=True)
        out_zip = bdir / f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}.zip"
        paused_save = False
        try:
            if rt and rt.is_running() and rt.proc and rt.proc.stdin:
                with rt.lock:
                    log_idx = len(rt.logs)
                try:
                    rt.proc.stdin.write("save-off\nsave-all flush\n")
                    rt.proc.stdin.flush()
                    paused_save = True
                    wait_until = time.time() + 2.5
                    while time.time() < wait_until:
                        with rt.lock:
                            recent = [x["t"] for x in rt.logs[log_idx:]]
                        if any("Saved the game" in ln for ln in recent):
                            break
                        time.sleep(0.1)
                except Exception:
                    pass
            with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for fp in (sdir / "world").rglob("*"):
                    if not fp.is_file():
                        continue
                    # 跳过 Windows 下被服务端独占锁定的 session.lock，防止在线热备份报 PermissionError
                    if fp.name.lower() == "session.lock":
                        continue
                    zf.write(fp, fp.relative_to(sdir))
            if prefix == "auto_world":
                keep = max(1, int(meta.get("backup_keep_count", 5) or 5))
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
                out_zip.unlink(missing_ok=True)
            except OSError:
                pass
            self._log(f"[错误] 备份失败：{e}", key=target)
            return None
        finally:
            if paused_save and rt and rt.is_running() and rt.proc and rt.proc.stdin:
                try:
                    rt.proc.stdin.write("save-on\n")
                    rt.proc.stdin.flush()
                except Exception:
                    pass
            if rt:
                rt.backing_up = False

    def backup_world(self, key: str = "") -> dict:
        target = key or self.active_key
        meta = self.instance_metas.get(target)
        if not meta:
            return {"ok": False, "error": "请先选中一个存档"}
        sdir = Path(meta["path"])
        if not (sdir / "world").exists():
            return {"ok": False, "error": "还没有检测到 world 存档文件夹"}
        rt = self.instances.get(target)
        if rt and rt.backing_up:
            return {"ok": False, "error": "当前正在备份中，请稍候…"}
        name_preview = f"world_{time.strftime('%Y%m%d_%H%M%S')}.zip"
        threading.Thread(
            target=self._perform_backup,
            args=(target, "world", False),
            daemon=True,
        ).start()
        return {"ok": True, "name": name_preview}

    def set_backup_policy(self, auto_mins: int, keep_count: int, key: str = "") -> dict:
        target = key or self.active_key
        meta = self.instance_metas.get(target)
        if not meta:
            return {"ok": False, "error": "请先选中一个存档"}
        mins = max(0, min(1440, int(auto_mins or 0)))
        keep = max(1, min(50, int(keep_count or 5)))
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
        meta = self.instance_metas.get(target)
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

    def delete_backup(self, zip_name: str, key: str = "") -> dict:
        target = key or self.active_key
        meta = self.instance_metas.get(target)
        if not meta:
            return {"ok": False, "error": "未找到当前存档"}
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

    def restore_backup(self, zip_name: str, key: str = "") -> dict:
        target = key or self.active_key
        meta = self.instance_metas.get(target)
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
        if rt.busy or rt.backing_up:
            return {"ok": False, "error": "当前服务器正在部署或备份中，请稍候…"}

        def _worker():
            was_running = False
            rt.busy = True
            rt.progress_text = f"正在安全回档 {zn}..."
            try:
                # 1. 运行中先安全关服，等待进程彻底退出
                if rt.is_running():
                    was_running = True
                    self.stop_server(target)
                    deadline = time.time() + 12.0
                    while time.time() < deadline and rt.is_running():
                        time.sleep(0.15)
                    if rt.is_running():
                        raise RuntimeError("服务器未能在 12 秒内安全关闭，已中止回档防损坏存档")

                # 2. 校验备份包结构并防 ZipSlip 路径穿越
                with zipfile.ZipFile(zp, "r") as zf:
                    infos = zf.infolist()
                    has_world_prefix = any(i.filename.replace("\\", "/").startswith("world/") for i in infos)
                    extract_root = sdir if has_world_prefix else (sdir / "world")
                    root_resolved = extract_root.resolve()
                    for info in infos:
                        norm = info.filename.replace("\\", "/")
                        if not norm or norm.startswith("/") or ".." in norm.split("/"):
                            raise RuntimeError(f"备份包包含非法路径：{info.filename}")
                        dest_check = (root_resolved / norm).resolve()
                        if dest_check != root_resolved and root_resolved not in dest_check.parents:
                            raise RuntimeError(f"备份包路径越界：{info.filename}")

                # 3. 回档前先为当前 world 留底（pre_restore_*.zip），防止后悔
                world_dir = sdir / "world"
                pre_name = ""
                if world_dir.exists():
                    bdir.mkdir(exist_ok=True)
                    pre_zip = bdir / f"pre_restore_{time.strftime('%Y%m%d_%H%M%S')}.zip"
                    with zipfile.ZipFile(pre_zip, "w", compression=zipfile.ZIP_DEFLATED) as zfw:
                        for fp in world_dir.rglob("*"):
                            if fp.is_file() and fp.name.lower() != "session.lock":
                                zfw.write(fp, fp.relative_to(sdir))
                    if not pre_zip.is_file():
                        raise RuntimeError("回档前保护备份创建失败，已取消回档")
                    pre_name = pre_zip.name
                    shutil.rmtree(world_dir)

                # 4. 解压目标备份包
                extract_root.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(zp, "r") as zf:
                    zf.extractall(extract_root)
                self._log(
                    f"[成功] 已从 {zn} 安全回档！" + (f"（原世界已留底为 {pre_name}）" if pre_name else ""),
                    key=target,
                )
                rt.progress_text = "回档完成"
                rt.busy = False
                if was_running:
                    self._log("[提示] 正在为你自动重新启动服务器…", key=target)
                    self.start_server({
                        "name": meta.get("name", target),
                        "version": meta.get("version", ""),
                        "port": int(meta.get("port", 25565) or 25565),
                        "mem_gb": int(meta.get("mem_gb", 4) or 4),
                        "offline_mode": bool(meta.get("offline_mode", True)),
                        "eula": True,
                    })
            except Exception as e:
                self._log(f"[错误] 回档失败：{e}", key=target)
                rt.progress_text = "回档失败"
            finally:
                rt.busy = False

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True}

    def open_server_dir(self, key: str = "") -> dict:
        target = key or self.active_key
        meta = self.instance_metas.get(target)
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

    def apply_scanned_root(self, path_str: str) -> dict:
        data_dir, sroot = core.normalize_data_and_server_root(Path(path_str))
        self.data_dir = data_dir
        self.server_root = sroot
        self.runtime_root = data_dir / "runtime"
        self.user_cfg["data_dir"] = str(data_dir)
        core.save_user_config(self.user_cfg)
        self._reload_instances(select_first=True)
        self._log(f"[成功] 已导入存档目录：{sroot}")
        return {"ok": True, "server_root": str(sroot)}

    def use_scanned_jar(self, jar_path: str) -> dict:
        self.custom_jar = jar_path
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
        webbrowser.open(url)
        return {"ok": True}

    # ---------------- 内置原版离线客户端 API ----------------
    def get_client_state(self, cursor: int = 0) -> dict:
        return self.client.get_state(cursor)

    def launch_client(
        self,
        version: str,
        username: str,
        mem_gb: int = 0,
        auto_join_addr: str = "",
        auto_join: bool = True,
    ) -> dict:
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
        actual_mem = recommended_client_mem_gb() if self.user_cfg["client_mem_gb"] == 0 else self.user_cfg["client_mem_gb"]
        return self.client.launch_offline(
            version=version,
            username=username,
            mem_gb=actual_mem,
            auto_join_addr=auto_join_addr if auto_join else "",
            custom_java=self.custom_java,
        )

    def stop_client(self) -> dict:
        return self.client.stop_client()

    def delete_client_version(self, folder_name: str) -> dict:
        return self.client.delete_installed_version(folder_name)

    def open_client_dir(self) -> dict:
        try:
            d = self.client.mc_dir
            os.startfile(str(d))
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def import_world_save(self, src_path: str = "") -> dict:
        """导入用户自己的本地世界存档（支持直接选含 level.dat 的目录，或选包含存档子目录的文件夹）"""
        try:
            if not self.active_key or self.active_key not in self.instance_metas:
                return {"ok": False, "error": "请先创建一个服务器存档，再导入世界"}
            rt = self.instances.get(self.active_key)
            if rt and rt.is_running():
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
            elif (src / "world" / "level.dat").is_file():
                world_src = src / "world"
            else:
                for child in src.iterdir():
                    if child.is_dir() and (child / "level.dat").is_file():
                        world_src = child
                        break

            if world_src is None:
                return {"ok": False, "error": "所选文件夹里未找到 level.dat（请选择你的单人存档文件夹，例如 .minecraft\\saves\\我的世界）"}

            meta = self.instance_metas[self.active_key]
            srv_dir = Path(meta.get("path") or (self.server_root / self.active_key))
            srv_dir.mkdir(parents=True, exist_ok=True)
            dst_world = srv_dir / "world"

            # 自动备份已有 world，防止误覆盖丢档
            backup_name = ""
            if dst_world.exists():
                backup_name = f"world_backup_{time.strftime('%Y%m%d_%H%M%S')}"
                dst_world.rename(srv_dir / backup_name)

            shutil.copytree(world_src, dst_world)
            self._log(f"[成功] 已导入本地世界存档：{world_src.name} → {srv_dir.name}\\world" + (f"（原存档已自动备份为 {backup_name}）" if backup_name else ""))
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
            self.shutdown_gracefully()
            if self._window:
                self._window.destroy()
        except Exception:
            pass
        return {"ok": True}


def main() -> None:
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
    init_x, init_y = _center_coords(init_w, init_h)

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
            # 1. 先确保进度条真正滑到 100% 并画出来，期间主窗口保持隐藏绝不抢跑
            splash.finish_to_full(wait=1.5)
            # 2. 进度条已显示 100% 后，再在下方显示主窗口让 WebView2 完成首帧绘制
            cx, cy = _center_coords(getattr(win, "width", init_w) or init_w, getattr(win, "height", init_h) or init_h)
            win.move(cx, cy)
            win.show()
        except Exception:
            pass
        time.sleep(0.28)
        splash.finish(wait=0.6)

    api._reveal_fn = reveal_window

    def on_loaded():
        # 等待 JS 渲染完首屏后再通过 notify_ui_ready 显示窗口，杜绝白屏提前弹出
        api.attach_window(win)

    def on_closing():
        api.shutdown_gracefully()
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
