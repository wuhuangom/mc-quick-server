# -*- coding: utf-8 -*-
"""
MC 原版离线客户端启动器模块（内置于开服器）
- 基于 minecraft-launcher-lib 8.0
- 仅支持纯原版 + 离线模式（免微软 OAuth，零额外账号门槛）
- 自动复用开服器已有的本机/便携 Java，缺失时自动下载精准匹配版本
- 支持一键直连房主本机或朋友的 Radmin VPN 服务器地址
"""

from __future__ import annotations

import re
import json
import subprocess
import threading
import time
import uuid
from pathlib import Path

import minecraft_launcher_lib as mll

import mc_quick_server as core
from mc_status import parse_address


def get_total_ram_gb() -> float:
    """获取 Windows 本机总物理内存（GB），失败时返回 16.0"""
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return stat.ullTotalPhys / (1024 ** 3)
    except Exception:
        pass
    return 16.0


def recommended_client_mem_gb() -> int:
    """根据本机物理内存自动推荐合适的原版客户端内存（2/4/6/8 GB）"""
    total = get_total_ram_gb()
    if total >= 30:
        return 8
    if total >= 15:
        return 6
    if total >= 7.5:
        return 4
    return 2


def offline_uuid(username: str) -> str:
    import hashlib
    digest = hashlib.md5(f"OfflinePlayer:{username}".encode("utf-8"), usedforsecurity=False).digest()
    return str(uuid.UUID(bytes=digest, version=3))


def is_valid_username(name: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_]{3,16}", (name or "").strip()))


def _is_mc_1_20_plus(version: str) -> bool:
    """判断版本是否支持 --quickPlayMultiplayer（1.20+、23w14a+ 快照及 26.x+）"""
    v = (version or "").strip()
    ms = re.match(r"^(\d{2})w(\d{2})", v)
    if ms:
        yy, ww = int(ms.group(1)), int(ms.group(2))
        return yy > 23 or (yy == 23 and ww >= 14)
    m = re.match(r"^(\d+)\.(\d+)", v)
    if not m:
        return False
    major, minor = int(m.group(1)), int(m.group(2))
    if major >= 26:
        return True
    if major == 1 and minor >= 20:
        return True
    return False


class ClientManager:
    def __init__(self, get_data_dir_fn, get_runtime_root_fn, get_version_meta_fn=None, get_download_source_fn=None):
        self._get_data_dir = get_data_dir_fn
        self._get_runtime_root = get_runtime_root_fn
        self._get_version_meta = get_version_meta_fn
        self._get_download_source = get_download_source_fn
        self.proc: subprocess.Popen | None = None
        self.status: str = "idle"  # idle / downloading / launching / running / error
        self.progress_pct: float = 0.0
        self.progress_text: str = "就绪"
        self.log_total = 0
        self.logs: list[dict] = []
        self.lock = threading.Lock()
        self.busy: bool = False
        self._max_progress: int = 100
        self._cur_progress: int = 0
        self._last_error: str = ""
        self.cancel_event = threading.Event()
        self._installed_lock = threading.Lock()
        self._versions_cache = {}
        self._next_scan = 0
        self._cached_root = None

    @property
    def mc_dir(self) -> Path:
        p = Path(self._get_data_dir()) / ".minecraft"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _log(self, text: str, level: str = "normal") -> None:
        ts = time.strftime("%H:%M:%S")
        with self.lock:
            self.log_total += 1
            self.logs.append({"t": f"[{ts}] {text}", "l": level})
            if len(self.logs) > 400:
                self.logs = self.logs[-400:]

    def _read_actual_game_version(self, folder_name: str) -> str | None:
        """读取 .minecraft/versions/<folder>/<folder>.json 里的真实游戏版本号（识别 HMCL 改名实例）"""
        try:
            ver_json = self.mc_dir / "versions" / folder_name / f"{folder_name}.json"
            if not ver_json.is_file():
                return None
            import json as _json
            data = _json.loads(ver_json.read_text(encoding="utf-8", errors="ignore"))
            patches = data.get("patches")
            if isinstance(patches, list):
                for p in patches:
                    if isinstance(p, dict) and p.get("id") == "game" and p.get("version"):
                        return str(p["version"]).strip()
            if data.get("id"):
                return str(data["id"]).strip()
        except Exception:
            pass
        return None

    def _version_data(self, version):
        try:
            path = self.mc_dir / "versions" / version / f"{version}.json"
            data = json.loads(path.read_text(encoding="utf8"))
            client = data["downloads"]["client"]
            if (data["id"] == version and isinstance(data["libraries"], list)
                    and client["url"] and client["sha1"]):
                return data
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def _has_client(self, version):
        data = self._version_data(version)
        if not data:
            return False
        try:
            size = (self.mc_dir / "versions" / version / f"{version}.jar").stat().st_size
            return size > 0 and size == data["downloads"]["client"].get("size", size)
        except OSError:
            return False

    def list_installed_versions(self) -> list[str]:
        return [v["id"] for v in self.list_installed_details()
                if not v["mismatch"] and not v["incomplete"]]

    def invalidate_installed(self):
        with self._installed_lock:
            self._next_scan = 0
            self._versions_cache.clear()

    def list_installed_details(self) -> list[dict]:
        root = self.mc_dir / "versions"
        with self._installed_lock:
            if self._cached_root != root or time.monotonic() >= self._next_scan:
                cache = {}
                for folder in sorted(root.iterdir()) if root.is_dir() else []:
                    name = folder.name
                    path = folder / (name + ".json")
                    jar = folder / (name + ".jar")
                    try:
                        st = path.stat()
                        size = jar.stat().st_size if jar.is_file() else 0
                        stamp = (st.st_mtime_ns, st.st_size, size)
                        old = self._versions_cache.get(folder)
                        if old and old[0] == stamp:
                            cache[folder] = old
                            continue
                        data = json.loads(path.read_text(encoding="utf8"))
                        actual = next((p["version"] for p in data.get("patches", [])
                                       if isinstance(p, dict) and p.get("id") == "game" and p.get("version")),
                                      data.get("id") or name)
                        client = data.get("downloads", {}).get("client", {})
                        valid = (data.get("id") == name and isinstance(data.get("libraries"), list)
                                 and client.get("sha1") and client.get("url") and size > 0
                                 and size == client.get("size", size))
                    except OSError:
                        continue
                    except (TypeError, ValueError, AttributeError):
                        actual, valid = name, False
                    cache[folder] = stamp, dict(id=name, actual=actual, mismatch=name != actual, incomplete=not valid)
                self._versions_cache = cache
                self._cached_root = root
                self._next_scan = time.monotonic() + 3
            return [dict(row) for _, row in self._versions_cache.values()]

    def delete_installed_version(self, folder_name: str) -> dict:
        """安全删除本地某个已安装的客户端版本目录"""
        import shutil
        if self.is_running() or self.busy:
            return {"ok": False, "error": "游戏正在运行或下载中，请先关闭后再删除"}
        name = (folder_name or "").strip()
        if not name or "/" in name or "\\" in name or ".." in name:
            return {"ok": False, "error": "无效的版本目录名"}
        versions_dir = (self.mc_dir / "versions").resolve()
        target = (versions_dir / name).resolve()
        if target.parent != versions_dir or not target.is_dir():
            return {"ok": False, "error": "未找到该版本目录"}
        try:
            shutil.rmtree(target)
            self.invalidate_installed()
            self._log(f"[提示] 已删除本地客户端版本：{name}", "info")
            return {"ok": True, "deleted": name}
        except Exception as e:
            return {"ok": False, "error": f"删除失败：{e}"}

    def get_state(self, cursor: int = 0) -> dict:
        if self.proc is not None and self.proc.poll() is not None and self.status == "running":
            code = self.proc.returncode
            self.status = "idle"
            self.progress_text = f"游戏已退出（返回码 {code}）"
            self._log(f"[提示] 游戏进程已关闭（返回码 {code}）", "info")
            self.proc = None

        with self.lock:
            total = self.log_total
            if cursor < 0 or cursor > total:
                cursor = 0
            new_logs = self.logs[-(total - cursor):] if cursor < total else []

        details = self.list_installed_details()
        return {
            "status": self.status,
            "busy": self.busy,
            "running": self.is_running(),
            "progress_pct": round(self.progress_pct, 1),
            "progress_text": self.progress_text,
            "mc_dir": str(self.mc_dir),
            "installed_versions": [v["id"] for v in details if not v["mismatch"] and not v["incomplete"]],
            "installed_details": details,
            "logs": new_logs,
            "log_total": total,
            "last_error": self._last_error,
        }

    def launch_offline(
        self,
        version: str,
        username: str,
        mem_gb: int = 4,
        auto_join_addr: str = "",
        custom_java: str = "",
    ) -> dict:
        if self.busy:
            return {"ok": False, "error": "客户端正在下载或启动中，请稍候…"}
        if self.is_running():
            return {"ok": False, "error": "游戏已经在运行中"}

        version = (version or "").strip()
        username = (username or "").strip()
        if not version:
            return {"ok": False, "error": "请先选择要启动的 MC 原版版本号"}
        if not username:
            return {"ok": False, "error": "请先填一个你自己的角色名（3~16位英文/数字/下划线）再启动游戏"}
        if not is_valid_username(username):
            return {"ok": False, "error": "离线角色名需为 3~16 位英文/数字/下划线（例如 Steve01）"}

        try:
            mem_gb = max(1, min(32, int(mem_gb)))
        except Exception:
            mem_gb = 4

        if auto_join_addr:
            try:
                parse_address(auto_join_addr)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        self.cancel_event.clear()
        self.busy = True
        self._last_error = ""
        self.status = "downloading"
        self.progress_pct = 2.0
        self.progress_text = f"正在准备 {version} 客户端…"
        try:
            threading.Thread(target=self._worker, daemon=True,
                             args=(version, username, mem_gb, (auto_join_addr or "").strip(), (custom_java or "").strip())).start()
        except Exception as exc:
            self.busy = False
            self.status = "error"
            self.progress_pct = 0
            self._last_error = self.progress_text = f"无法启动客户端任务：{exc}"
            return {"ok": False, "error": self._last_error}
        return {"ok": True}

    def _guess_java_major(self, version: str) -> int:
        # 1. 最优先：直接读取本地 .minecraft/versions/<ver>/<ver>.json 里的真实 javaVersion
        try:
            ver_json = self.mc_dir / "versions" / version / f"{version}.json"
            if ver_json.is_file():
                import json as _json
                data = _json.loads(ver_json.read_text(encoding="utf-8", errors="ignore"))
                jv = data.get("javaVersion")
                if isinstance(jv, dict) and jv.get("majorVersion"):
                    return int(jv["majorVersion"])
        except Exception:
            pass
        # 2. 次优先：从在线版本清单获取
        if self._get_version_meta:
            try:
                meta = self._get_version_meta(version)
                if meta and meta.get("javaVersion"):
                    return int(meta["javaVersion"].get("majorVersion", 21))
            except Exception:
                pass
        # 3. 最后兜底：按版本号规律精确估算
        return core.guess_required_java_major(version)

    def _ensure_java(self, req_major: int, custom_java: str) -> str:
        if custom_java and Path(custom_java).is_file():
            maj = core.parse_java_major(Path(custom_java))
            if maj and maj < req_major:
                self._log(f"[警告] 手动指定的 Java 版本为 {maj}，当前游戏需要 Java {req_major}，可能会启动失败！", "warn")
            self._log(f"[Java] 使用手动指定 Java：{custom_java}", "info")
            return custom_java

        runtime_root = Path(self._get_runtime_root())
        local = core.find_local_javas(runtime_root)
        best = core.pick_best_java(local, req_major)
        if best:
            self._log(f"[Java] 已匹配到 Java {req_major}：{best}", "ok")
            return str(best)

        self._log(f"[Java] 未找到 Java {req_major}，正在自动下载便携版 JRE…", "info")
        self.progress_text = f"正在下载 Java {req_major} 运行环境…"

        def progress(pct, text):
            self.progress_pct = min(94, 88 + pct * .06)
            self.progress_text = f"Java {req_major}: {text}"

        return str(core.install_java(runtime_root, req_major, progress, self._log, self.cancel_event))

    def _ensure_files(self, version, mc_dir_str):
        # Recheck installed files even after interrupted installations.
        local_metadata = self._version_data(version)
        if local_metadata and self._get_version_meta:
            cached = self._get_version_meta(version) or {}
            expected = cached.get("sha1")
            if expected and core.sha1_of_file(self.mc_dir / "versions" / version / f"{version}.json").lower() != expected.lower():
                local_metadata = None
        # 先并发测 3 个下载源的延迟并选最低延迟源（支持自动/仅国内镜像/仅官方源）
        mode = "auto"
        if self._get_download_source:
            try:
                mode = str(self._get_download_source() or "auto")
            except Exception:
                mode = "auto"

        import concurrent.futures
        probe_targets = []
        if mode == "mirror":
            probe_targets = [("bmclapi", core.BMCLAPI_MANIFEST, "BMCLAPI 国内镜像")]
        elif mode == "official":
            probe_targets = [("mojang", core.MOJANG_MANIFEST, "Mojang 官方源")]
        else:
            probe_targets = [
                ("bmclapi", core.BMCLAPI_MANIFEST, "BMCLAPI 国内镜像"),
                ("mojang", core.MOJANG_MANIFEST, "Mojang 官方源"),
            ]

        chosen_key = "mojang"
        chosen_name = "Mojang 官方源"
        if len(probe_targets) > 1 and not local_metadata:
            self._log(f"[测速] 正在并发测试 {len(probe_targets)} 个客户端下载源的连接延迟…", "info")
            results = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(probe_targets)) as pool:
                fmap = {pool.submit(core._probe_url_latency_ms, url, 3.0): (k, url, name) for k, url, name in probe_targets}
                for fut in concurrent.futures.as_completed(fmap):
                    k, url, name = fmap[fut]
                    try:
                        ms = fut.result()
                    except Exception:
                        ms = 0.0
                    results.append((ms, k, name))
                    if ms > 0:
                        self._log(f"[延迟] {name}：{ms:.0f} ms", "info")
                    else:
                        self._log(f"[延迟] {name}：超时或不可用", "warn")
            results.sort(key=lambda x: (0 if x[0] > 0 else 1, x[0] if x[0] > 0 else 999999.0))
            best_ms, best_k, best_name = results[0]
            if best_ms > 0:
                chosen_key, chosen_name = best_k, best_name
                self._log(f"[择优] 客户端选用最低延迟源：{chosen_name}（{best_ms:.0f} ms）", "ok")
            else:
                self._log("[提醒] 测速均超时，默认尝试 BMCLAPI 镜像并自动回退官方源", "warn")
                chosen_key, chosen_name = "bmclapi", "BMCLAPI 国内镜像"
        elif len(probe_targets) == 1:
            chosen_key, _, chosen_name = probe_targets[0]
            self._log(f"[设置] 按你的下载源偏好使用：{chosen_name}", "info")

        self._log(f"[下载] 正在校验 {version}，仅下载缺失或损坏的文件…", "info")
        self.progress_text = f"正在检查 MC {version} 客户端…"
        self._max_progress = 100
        self._cur_progress = 0
        last_stage = [""]

        def _translate_status(raw: str) -> tuple[str, str]:
            s = str(raw or "").strip()
            low = s.lower()
            if "libraries" in low:
                return "正在下载运行库文件…", "正在下载运行库文件…"
            if "assets" in low:
                return "正在下载音效与材质资源…", "正在下载音效与材质资源…"
            if "extract" in low:
                return "正在解压本地组件…", "正在解压本地组件…"
            if "installation complete" in low:
                return "客户端文件准备完成…", ""
            if low.startswith("download ") and s.lower().endswith(".jar"):
                fn = s[9:].strip()
                return f"正在下载核心 {fn}…", f"正在下载核心 {fn}…"
            if low.startswith("download "):
                return f"正在下载：{s[9:].strip()}", ""
            return s, ""

        def set_status(text: str):
            zh, stage = _translate_status(text)
            self.progress_text = zh
            if stage and stage != last_stage[0]:
                last_stage[0] = stage
                self._log(f"[下载] {stage}", "info")

        def set_progress(val: int):
            self._cur_progress = int(val)
            ratio = self._cur_progress / max(1, self._max_progress)
            self.progress_pct = max(5.0, min(88.0, 5.0 + ratio * 83.0))

        def set_max(val: int):
            self._max_progress = max(1, int(val))

        def _rewrite_url(u: str, mirror: str) -> str:
            if mirror == "bmclapi":
                return (
                    u.replace("https://piston-meta.mojang.com", core.BMCLAPI_BASE)
                    .replace("https://launchermeta.mojang.com", core.BMCLAPI_BASE)
                    .replace("https://piston-data.mojang.com", core.BMCLAPI_BASE)
                    .replace("https://launcher.mojang.com", core.BMCLAPI_BASE)
                    .replace("https://libraries.minecraft.net", f"{core.BMCLAPI_BASE}/maven")
                    .replace("https://resources.download.minecraft.net", f"{core.BMCLAPI_BASE}/assets")
                )
            return u

        # 关键修复：
        # 1) 使用线程本地 Session（32线程并发安全 + 连接池复用）
        # 2) 单文件严格超时 (8s连接 / 25s读取)，非 200 状态抛异常以真正触发备用源回退
        # 3) 写入 .part 校验 SHA1 后再原子替换，杜绝损坏半残文件
        # 4) 直接通过镜像清单拿 version_json URL + sha1，调用 do_version_install，彻底绕过 mll 硬编码的 Mojang 清单请求
        import hashlib
        import lzma
        import os
        import requests
        from requests.adapters import HTTPAdapter
        import minecraft_launcher_lib._helper as _mll_helper
        import minecraft_launcher_lib.install as _mll_install

        orig_dl = _mll_install.download_file
        orig_helper_dl = _mll_helper.download_file
        orig_install_libs = _mll_install.install_libraries
        orig_install_assets = _mll_install.install_assets
        orig_install_jvm = _mll_install.install_jvm_runtime
        tls = threading.local()
        sessions_created: list = []
        sessions_lock = threading.Lock()
        path_locks: dict[str, threading.Lock] = {}
        path_locks_guard = threading.Lock()

        def _get_path_lock(p: str) -> threading.Lock:
            key = os.path.normcase(os.path.abspath(p))
            with path_locks_guard:
                lk = path_locks.get(key)
                if lk is None:
                    lk = threading.Lock()
                    path_locks[key] = lk
                return lk

        def _get_session():
            sess = getattr(tls, "session", None)
            if sess is None:
                sess = requests.Session()
                adapter = HTTPAdapter(pool_connections=32, pool_maxsize=32, max_retries=1)
                sess.mount("https://", adapter)
                sess.mount("http://", adapter)
                tls.session = sess
                with sessions_lock:
                    sessions_created.append(sess)
            return sess

        def _sha1_file(p: str) -> str:
            h = hashlib.sha1()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            return h.hexdigest()

        def _single_fetch(cu: str, path: str, sha1=None, lzma_compressed=False, has_alt=False) -> bool:
            # 主客户端核心（如 1.20.1.jar）启用 32 线程并发 Range 分段下载，不浪费探测小库文件
            tmp_p = f"{path}.part.{threading.get_ident()}"
            if not lzma_compressed and os.path.basename(path) == f"{version}.jar":
                try:
                    used_p = core._parallel_range_download(
                        cu,
                        Path(tmp_p),
                        progress_cb=lambda pct, txt: setattr(self, "progress_pct", max(5.0, min(88.0, 5.0 + pct * 0.83))) or setattr(self, "progress_text", f"{Path(path).name}: {txt}"),
                        log_cb=lambda m: self._log(m, "info"),
                        timeout=25,
                        stop_flag=self.cancel_event,
                        workers=32,
                        slow_abort_mb=1.0 if has_alt else 0.0,
                    )
                    if used_p:
                        if sha1:
                            actual_h = _sha1_file(tmp_p)
                            if actual_h.lower() != sha1.lower():
                                raise RuntimeError(f"SHA1 mismatch for {cu}")
                        os.replace(tmp_p, path)
                        return True
                except Exception:
                    try:
                        if os.path.exists(tmp_p):
                            os.remove(tmp_p)
                    except OSError:
                        pass
                    # 并发下载探测/传输异常或低速中止时，直接抛给上层秒切备用源，避免单流继续死磕坏链
                    raise
                # 仅当源正常响应但不支持 Range（返回 False）时回退下方单流下载

            sess = _get_session()
            r = sess.get(
                cu,
                stream=True,
                timeout=(8, 25),
                headers={"User-Agent": core.USER_AGENT},
            )
            try:
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}: {cu}")
                try:
                    if lzma_compressed:
                        raw = lzma.decompress(r.content)
                        with open(tmp_p, "wb") as f:
                            f.write(raw)
                    else:
                        with open(tmp_p, "wb") as f:
                            for chunk in r.iter_content(chunk_size=1024 * 64):
                                if self.cancel_event.is_set():
                                    raise RuntimeError("已取消客户端下载")
                                if chunk:
                                    f.write(chunk)
                    if sha1:
                        actual_h = _sha1_file(tmp_p)
                        if actual_h.lower() != sha1.lower():
                            raise RuntimeError(f"SHA1 mismatch for {cu}")
                    os.replace(tmp_p, path)
                    return True
                except Exception:
                    try:
                        if os.path.exists(tmp_p):
                            os.remove(tmp_p)
                    except OSError:
                        pass
                    raise
            finally:
                r.close()

        def _mirrored_dl(url, path, callback=None, sha1=None, lzma_compressed=False, session=None, minecraft_directory=None, overwrite=False):
            if self.cancel_event.is_set():
                raise RuntimeError("已取消客户端下载")
            if callback is None:
                callback = {}
            if minecraft_directory is not None:
                _mll_helper.check_path_inside_minecraft_directory(minecraft_directory, path)
            with _get_path_lock(path):
                if self.cancel_event.is_set():
                    raise RuntimeError("已取消客户端下载")
                if os.path.isfile(path) and not overwrite and (local_metadata or Path(path).name != f"{version}.json"):
                    if sha1 is None:
                        return False
                    try:
                        if _sha1_file(path).lower() == sha1.lower():
                            return False
                    except Exception:
                        pass
                parent_dir = os.path.dirname(path)
                if parent_dir:
                    os.makedirs(parent_dir, exist_ok=True)
                callback.get("setStatus", lambda *_: None)("Download " + os.path.basename(path))

                if mode == "official":
                    order = ("mojang",)
                elif mode == "mirror":
                    order = ("bmclapi",)
                else:
                    order = (chosen_key, "bmclapi", "mojang")
                candidates = []
                for alt in order:
                    au = _rewrite_url(url, alt)
                    if au not in candidates:
                        candidates.append(au)
                last_exc = None
                for idx_c, cu in enumerate(candidates):
                    has_alt = idx_c < len(candidates) - 1
                    try:
                        return _single_fetch(
                            cu,
                            path,
                            sha1=sha1,
                            lzma_compressed=bool(lzma_compressed),
                            has_alt=has_alt,
                        )
                    except Exception as ex:
                        last_exc = ex
                if last_exc is not None:
                    raise last_exc
                raise RuntimeError(f"下载失败：{url}")

        # 提升并发线程数到 32，大幅加快 3000+ 资源与运行库文件下载速度
        import platform as _platform
        def _fast_libs(id, libraries, path, callback, max_workers=None):
            filtered = libraries
            if _platform.machine().lower() in ("amd64", "x86_64"):
                filtered = [
                    lib for lib in libraries
                    if not str(lib.get("name", "")).endswith((":natives-windows-arm64", ":natives-windows-x86"))
                ]
            return orig_install_libs(id, filtered, path, callback, max_workers=32)

        def _fast_assets(data, path, callback, max_workers=None):
            return orig_install_assets(data, path, callback, max_workers=32)

        # 先从镜像清单拿目标版本的 {url, sha1}，避免 mll 硬编码访问 launchermeta.mojang.com
        ver_meta_url = None
        ver_meta_sha1 = None
        if not local_metadata:
            if self._get_version_meta:
                try:
                    vm = self._get_version_meta(version)
                    if isinstance(vm, dict) and vm.get("url"):
                        ver_meta_url = vm["url"]
                        ver_meta_sha1 = vm.get("sha1")
                except Exception:
                    pass
            if not ver_meta_url:
                manifest_order = [u for _, u, _ in probe_targets]
                if chosen_key == "mojang" and core.MOJANG_MANIFEST in manifest_order:
                    manifest_order.remove(core.MOJANG_MANIFEST)
                    manifest_order.insert(0, core.MOJANG_MANIFEST)
                for m_url in manifest_order:
                    try:
                        m_data = core.http_get_json(m_url, timeout=12)
                        for entry in m_data.get("versions", []):
                            if entry.get("id") == version and entry.get("url"):
                                ver_meta_url = entry["url"]
                                ver_meta_sha1 = entry.get("sha1")
                                break
                        if ver_meta_url:
                            break
                    except Exception:
                        continue

        # 跳过 mll 内置的无超时直连 Mojang JVM 下载（统一由下方 _ensure_java 复用本机或国内镜像便携版 JRE）
        core.check_space(self.mc_dir, 512 * 1024 * 1024)
        _mll_helper.download_file = _mirrored_dl
        _mll_install.download_file = _mirrored_dl
        _mll_install.install_libraries = _fast_libs
        _mll_install.install_assets = _fast_assets
        _mll_install.install_jvm_runtime = lambda *a, **kw: None
        try:
            cb_dict = {
                "setStatus": set_status,
                "setProgress": set_progress,
                "setMax": set_max,
            }
            if local_metadata:
                _mll_install.do_version_install(version, mc_dir_str, cb_dict)
            elif ver_meta_url:
                _mll_install.do_version_install(version, mc_dir_str, cb_dict, url=ver_meta_url, sha1=ver_meta_sha1)
            else:
                raise RuntimeError(f"未在版本清单中找到 {version}，请检查网络或切换下载源后重试")
        finally:
            self.invalidate_installed()
            _mll_helper.download_file = orig_helper_dl
            _mll_install.download_file = orig_dl
            _mll_install.install_libraries = orig_install_libs
            _mll_install.install_assets = orig_install_assets
            _mll_install.install_jvm_runtime = orig_install_jvm
            with sessions_lock:
                _snaps = list(sessions_created)
                sessions_created.clear()
            for _s in _snaps:
                try:
                    _s.close()
                except Exception:
                    pass
        # 旧版（如 1.7.10）virtual/legacy 与 pre-1.6 资源映射补齐，防止进游戏无音效
        try:
            vdata = self._version_data(version) or {}
            asset_id = str(vdata.get("assets") or (vdata.get("assetIndex") or {}).get("id") or "")
            if asset_id:
                idx_file = self.mc_dir / "assets" / "indexes" / f"{asset_id}.json"
                if idx_file.is_file():
                    idx_obj = json.loads(idx_file.read_text(encoding="utf-8", errors="ignore"))
                    objects = idx_obj.get("objects") or {}
                    if idx_obj.get("virtual") or idx_obj.get("map_to_resources"):
                        import shutil as _shutil
                        dest_root = (self.mc_dir / "resources") if idx_obj.get("map_to_resources") else (self.mc_dir / "assets" / "virtual" / asset_id)
                        objs_root = self.mc_dir / "assets" / "objects"
                        for rel, info in objects.items():
                            h = info.get("hash", "") if isinstance(info, dict) else ""
                            if len(h) < 2:
                                continue
                            src_f = objs_root / h[:2] / h
                            dst_f = dest_root / rel
                            if src_f.is_file() and not dst_f.exists():
                                dst_f.parent.mkdir(parents=True, exist_ok=True)
                                _shutil.copy2(src_f, dst_f)
        except Exception:
            pass
        self._log(f"[成功] MC {version} 客户端文件校验完成！", "ok")

    def _worker(self, version: str, username: str, mem_gb: int, auto_join_addr: str, custom_java: str) -> None:
        try:
            self._log(f"[启动] 目标版本：{version} | 角色名：{username} | 内存：{mem_gb}G", "info")
            mc_dir_str = str(self.mc_dir)

            # 1. 下载 / 校验游戏客户端文件（同时防范 HMCL 改名导致文件夹名与真实版本不一致）
            ver_dir = self.mc_dir / "versions" / version
            actual_ver = self._read_actual_game_version(version)
            if actual_ver and actual_ver != version:
                backup_name = f"{version}_实际{actual_ver}_{time.strftime('%H%M%S')}"
                try:
                    ver_dir.rename(self.mc_dir / "versions" / backup_name)
                    self._log(
                        f"[提醒] 检测到本地 versions\\{version} 里实际装的是 {actual_ver}（已自动备份为 {backup_name}），正在为你下载真正的 {version}…",
                        "warn",
                    )
                except Exception as e:
                    self._log(f"[提醒] 检测到本地 {version} 实际为 {actual_ver}，重命名备份失败：{e}", "warn")
                    raise RuntimeError("版本目录冲突，无法自动备份，请先检查目录") from e
            self._ensure_files(version, mc_dir_str)

            # 2. 匹配或自动下载对应版本 Java
            if self.cancel_event.is_set():
                raise RuntimeError("已取消客户端下载")
            req_java = self._guess_java_major(version)
            self.progress_pct = 90.0
            self.progress_text = f"正在匹配 Java {req_java}…"
            java_exe = str(core.java_binary(self._ensure_java(req_java, custom_java)))

            # 3. 构造离线启动参数
            if self.cancel_event.is_set():
                raise RuntimeError("已取消客户端下载")
            self.status = "launching"
            self.progress_pct = 95.0
            self.progress_text = "正在拉起游戏窗口…"

            options: dict = {
                "username": username,
                "uuid": offline_uuid(username),
                "token": "0",
                "executablePath": java_exe,
                "gameDirectory": mc_dir_str,
                "launcherName": "MCQuickServer",
                "launcherVersion": "1.4.2",
                "jvmArguments": [f"-Xmx{mem_gb}G", f"-Xms{min(1, mem_gb)}G"],
            }

            ver_json_path = self.mc_dir / "versions" / version / f"{version}.json"
            ver_json_text = ""
            try:
                if ver_json_path.is_file():
                    ver_json_text = ver_json_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                pass
            has_quick_play = ("quickPlayMultiplayer" in ver_json_text) if ver_json_text else _is_mc_1_20_plus(version)

            if auto_join_addr:
                host, port_num = parse_address(auto_join_addr)
                port = str(port_num)
                display_host = f"[{host}]" if ":" in host else host
                if has_quick_play:
                    options["quickPlayMultiplayer"] = f"{display_host}:{port}"
                else:
                    options["server"] = host
                    options["port"] = port
                self._log(f"[联机] 启动后自动直连：{display_host}:{port}", "info")

            # 中文路径/用户名下为未内置 jna.tmpdir 的老版本准备纯 ASCII natives 目录
            import os as _os, tempfile as _tf
            if "jna.tmpdir" not in ver_json_text and (not mc_dir_str.isascii() or not _tf.gettempdir().isascii()):
                ascii_dir = Path(_os.environ.get("PUBLIC", r"C:\Users\Public")) / "MCQuickServer_Natives" / re.sub(r"[^A-Za-z0-9._-]", "_", version)
                try:
                    ascii_dir.mkdir(parents=True, exist_ok=True)
                    mll.natives.extract_natives(version, mc_dir_str, str(ascii_dir))
                    options["nativesDirectory"] = str(ascii_dir)
                    options["jvmArguments"].extend([
                        f"-Djna.tmpdir={ascii_dir}",
                        f"-Dio.netty.native.workdir={ascii_dir}",
                    ])
                except Exception:
                    pass

            cmd = mll.command.get_minecraft_command(version, mc_dir_str, options)
            # 清理 mll 8.0 未展开的占位符；旧版修正 --userType legacy
            cleaned_cmd: list[str] = []
            skip_next = False
            for idx_c, tok in enumerate(cmd):
                if skip_next:
                    skip_next = False
                    continue
                if tok in ("--clientId", "--xuid") and idx_c + 1 < len(cmd) and cmd[idx_c + 1].startswith("${"):
                    skip_next = True
                    continue
                if tok == "msa" and idx_c > 0 and cmd[idx_c - 1] == "--userType" and re.match(r"^1\.(?:[0-9]|1[0-5])(?:\.|$)", version):
                    cleaned_cmd.append("legacy")
                    continue
                cleaned_cmd.append(tok)
            cmd = cleaned_cmd

            creationflags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
            self.proc = subprocess.Popen(
                cmd,
                cwd=mc_dir_str,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
            # 后台按行读取合并后的 stdout/stderr，仅在异常退出时输出最后 20 行真实报错
            proc_ref = self.proc

            def _watch_output():
                from collections import deque
                tail = deque(maxlen=20)
                try:
                    if proc_ref.stdout:
                        with proc_ref.stdout as stream:
                            for raw_line in iter(stream.readline, b""):
                                try:
                                    ln = raw_line.decode("utf-8").strip()
                                except UnicodeDecodeError:
                                    ln = raw_line.decode("gbk", errors="replace").strip()
                                if ln:
                                    tail.append(ln)
                    rc = proc_ref.wait()
                    if rc != 0 and tail:
                        for ln in tail:
                            lvl = "err" if any(k in ln for k in ("ERROR", "FATAL", "Error", "Exception", "错误", "Crash")) else "warn"
                            self._log(f"[游戏输出] {ln}", lvl)
                except Exception:
                    pass

            threading.Thread(target=_watch_output, daemon=True).start()
            self.status = "running"
            self.progress_pct = 100.0
            self.progress_text = f"MC {version} 运行中（{username}）"
            self._log(f"[成功] 已启动 Minecraft {version}！请稍候几秒等待游戏窗口出现。", "ok")
        except Exception as e:
            if self.cancel_event.is_set() or "取消" in str(e):
                self.status = "idle"
                self._last_error = ""
                self.progress_pct = 0.0
                self.progress_text = "已取消下载"
                self._log("[提示] 客户端下载已取消（已下载的完整文件会保留，下次可继续）", "warn")
            else:
                self.status = "error"
                self._last_error = str(e)
                self.progress_text = f"启动失败：{e}"
                self._log(f"[错误] 启动游戏失败：{e}", "err")
        finally:
            self.invalidate_installed()
            self.busy = False
            self.cancel_event.clear()

    def cancel_download(self) -> dict:
        if not self.busy or self.status != "downloading":
            return {"ok": False, "error": "当前没有正在进行的客户端下载"}
        self.cancel_event.set()
        self.progress_text = "正在取消下载…"
        self._log("[提示] 正在取消客户端下载，请稍候…", "warn")
        return {"ok": True}

    def stop_client(self) -> dict:
        if not self.is_running():
            return {"ok": False, "error": "当前没有运行中的游戏"}
        try:
            self.proc.terminate()
            self.status = "idle"
            self.progress_text = "已手动关闭游戏"
            self._log("[提示] 已发送关闭指令", "info")
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}
