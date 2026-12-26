"""Offline v1.2.1 regression checks. All filesystem mutations use a temporary data root."""
import gzip
import hashlib
import json
import tempfile
import threading
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

import mc_webview_app as app


class RegressionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        config = {"data_dir": str(self.root), "agreed_disclaimer": True}
        with patch.object(app.core, "load_user_config", return_value=config), \
                patch.object(threading.Thread, "start"):
            self.api = app.BridgeAPI()
        save = patch.object(app.core, "save_user_config")
        save.start()
        self.addCleanup(save.stop)
        self.cfg = {"name": "demo", "version": "1.20.1", "port": 25565}
        self.assertTrue(self.api.create_server_only(self.cfg)["ok"])
        self.rt = self.api.instances["demo"]
        self.dir = self.rt.server_dir
        self.world = self.dir / "world"
        self.world.mkdir()
        self.level = self.world / "level.dat"
        self.original = gzip.compress(b"\x0a\x00\x00\x0a\x00\x04Data\x00\x00")
        self.level.write_bytes(self.original)
        self.backups = self.dir / "backups"
        self.backups.mkdir()
        self.client = self.api.client

    def run_sync(self, method, *args):
        with patch.object(threading.Thread, "start", lambda t: t.run()):
            return method(*args)

    def backup(self):
        r = self.run_sync(self.api.backup_world)
        self.assertTrue(r["ok"])
        self.assertTrue((self.backups / r["name"]).is_file())
        return r["name"]

    def test_invalid_restore(self):
        for files in [{}, {"readme": b"demo"}, {"world/level.dat": b""},
                      {"world/level.dat": b"bad"}, {"world/level.dat": self.original, "extra": b"bad"}]:
            with zipfile.ZipFile(self.backups / "bad.zip", "w") as z:
                for k, v in files.items():
                    z.writestr(k, v)
            self.run_sync(self.api.restore_backup, "bad.zip")
            self.assertEqual(self.level.read_bytes(), self.original)
            self.assertNotEqual(self.rt.progress_text, "回档完成")
            self.assertFalse(self.rt.restoring)
            self.assertFalse(list(self.backups.glob("pre_restore*")))

    def test_round_trip_and_protection(self):
        name = self.backup()
        self.level.write_bytes(b"changed")
        self.run_sync(self.api.restore_backup, name)
        self.assertEqual(self.level.read_bytes(), self.original)
        with zipfile.ZipFile(next(self.backups.glob("pre_restore*.zip"))) as z:
            self.assertEqual(z.read("world/level.dat"), b"changed")
        self.assertEqual(self.rt.progress_text, "回档完成")

    def test_rollback_on_rename_failure(self):
        name = self.backup()
        self.level.write_bytes(b"changed")
        rename = Path.rename

        def fail_stage(src, dest):
            if src.parent.name.startswith(".restore-"):
                raise PermissionError("simulated file lock")
            return rename(src, dest)

        with patch.object(Path, "rename", fail_stage):
            self.run_sync(self.api.restore_backup, name)
        self.assertEqual(self.level.read_bytes(), b"changed")
        self.assertEqual(self.rt.progress_text, "回档失败")

    def test_preserve_backups(self):
        name = self.backup()
        r = self.api.delete_instance("demo")
        self.assertTrue(r["ok"])
        self.assertFalse(self.dir.exists())
        with zipfile.ZipFile(Path(r["archive"]) / name) as z:
            self.assertEqual(z.read("world/level.dat"), self.original)

    def test_archive_failure_aborts_deletion(self):
        self.backup()
        with patch.object(Path, "rename", side_effect=PermissionError):
            self.assertFalse(self.api.delete_instance("demo")["ok"])
        self.assertTrue(self.level.exists())

    def test_duplicate_and_existing(self):
        for method in [self.api.create_server_only, self.api.start_server]:
            self.assertFalse(method(dict(self.cfg, version="1.21.1"))["ok"])
        self.assertEqual(self.api.instance_metas["demo"]["version"], "1.20.1")
        with patch.object(threading.Thread, "start"):
            self.assertTrue(self.api.start_server(dict(self.cfg, key="demo"))["ok"])

    def test_directory_isolation(self):
        other = self.root / "B"
        app.core.write_instance_meta(other / "servers" / "demo", self.cfg)
        self.rt.proc = Mock()
        self.rt.proc.poll.return_value = None
        for method in [self.api.confirm_setup_dir, self.api.apply_scanned_root]:
            self.assertFalse(method(str(other))["ok"])
        self.rt.proc = None
        self.assertTrue(self.api.confirm_setup_dir(str(other))["ok"])
        self.assertIsNot(self.rt, self.api.instances["demo"])
        self.assertFalse(self.api.stop_server()["ok"])

    def test_busy_delete(self):
        for attr in ("busy", "backing_up", "restoring"):
            setattr(self.rt, attr, True)
            self.assertFalse(self.api.delete_instance("demo")["ok"])
            self.assertFalse(self.api.confirm_setup_dir(str(self.root / "B"))["ok"])
            setattr(self.rt, attr, False)
        self.assertTrue(self.level.exists())

    def test_backup_reserved_before_thread(self):
        with patch.object(threading.Thread, "start"):
            self.assertTrue(self.api.backup_world()["ok"])
            self.assertFalse(self.api.delete_instance("demo")["ok"])
            self.assertFalse(self.api.backup_world()["ok"])

    def test_server_log_rollover(self):
        for i in range(1200):
            self.rt.add_log(str(i))
        cursor = self.api.get_state()["log_total"]
        self.rt.add_log("new")
        self.assertEqual(self.api.get_state(cursor)["logs"][0]["t"], "new")
        self.assertEqual(len(self.api.get_state()["logs"]), 1000)
        self.assertFalse(self.api.get_state(cursor+1)["logs"])

    def test_client_log_rollover(self):
        for i in range(501):
            self.client._log(str(i))
        cursor = self.client.get_state()["log_total"]
        self.client._log("new")
        self.assertTrue(self.client.get_state(cursor)["logs"][0]["t"].endswith("new"))
        self.assertEqual(len(self.client.get_state()["logs"]), 400)

    def test_client_repair(self):
        c = self.client
        v = "1.20.1"
        path = c.mc_dir / "versions" / v
        path.mkdir(parents=True)
        jar = path / (v + ".jar")
        payload = b"test data"
        info = {"url": "https://example.invalid/file", "sha1": hashlib.sha1(payload).hexdigest(),
                "size": len(payload)}
        meta = {"id": v, "libraries": [], "downloads": {"client": info}}
        (path / (v + ".json")).write_text(json.dumps(meta))
        self.assertNotIn(v, c.list_installed_versions())

        def fake_fetch(url, target, **kw):
            target.write_bytes(payload)
            return True

        with patch.object(app.core, "_parallel_range_download", side_effect=fake_fetch) as fetch, \
                patch("requests.Session.get", side_effect=AssertionError("unexpected network")):
            c._ensure_files(v, str(c.mc_dir))
            self.assertEqual(jar.read_bytes(), payload)
            jar.write_bytes(b"x" * len(payload))
            c._ensure_files(v, str(c.mc_dir))
            self.assertEqual(jar.read_bytes(), payload)
            c._ensure_files(v, str(c.mc_dir))
            self.assertEqual(fetch.call_count, 2)
            self.assertIn(v, c.list_installed_versions())

    def test_simultaneous_port_reservation(self):
        gate = threading.Event()
        with patch.object(self.api, "_deploy_worker", side_effect=lambda *args: gate.wait(5)):
            try:
                with ThreadPoolExecutor(2) as pool:
                    results = list(pool.map(self.api.start_server, [dict(self.cfg, name=x) for x in ("a", "b")]))
                self.assertEqual(sum(r["ok"] for r in results), 1)
            finally:
                gate.set()

    def test_whitelist(self):
        p = self.dir / "server.properties"
        app.core.update_server_properties(p, 25565, False)
        self.assertIn("white-list=false", p.read_text())
        for mode in (True, False):
            p.write_text("white-list=true\nenforce-whitelist=true\n")
            app.core.update_server_properties(p, 25565, mode)
            for key in ("white-list", "enforce-whitelist"):
                self.assertIn(key + "=true", p.read_text())

    def test_same_second(self):
        with patch.object(app.time, "strftime", return_value="fixed"):
            first = self.backup()
            second = self.backup()
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.api.list_backups()["items"]), 2)

    def test_hot_backup_after_log_rollover(self):
        for i in range(1100):
            self.rt.add_log(str(i))
        proc = self.rt.proc = Mock()
        proc.poll.return_value = None
        proc.stdin.write.side_effect = lambda text: self.rt.add_log("Saved the game")
        self.backup()
        proc.stdin.write.assert_called_with("save-on\n")

    def test_hot_backup_timeout(self):
        proc = self.rt.proc = Mock()
        proc.poll.return_value = None
        with patch.object(app.time, "monotonic", side_effect=[0, 31]):
            self.run_sync(self.api.backup_world)
        proc.stdin.write.assert_called_with("save-on\n")
        self.assertFalse(list(self.backups.iterdir()))
        self.assertFalse(self.rt.backing_up)

    def test_restart_reservation_released_on_failure(self):
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("test")):
            self.assertFalse(self.api.start_server(dict(self.cfg, key="demo"))["ok"])
        self.assertFalse(self.rt.busy)
        with patch.object(threading.Thread, "start"):
            self.assertTrue(self.api.start_server(dict(self.cfg, name="other"))["ok"])

    def test_metadata_assets_and_library_repair(self):
        c = self.client
        v = "1.20.1"
        ver = c.mc_dir / "versions" / v
        ver.mkdir(parents=True)
        (ver / (v + ".json")).write_bytes(b"{")
        files = {}

        def entry(name, content):
            url = "https://example.invalid/" + name
            files[url] = content
            return {"sha1": hashlib.sha1(content).hexdigest(), "url": url}

        asset = b"test sound"
        h = hashlib.sha1(asset).hexdigest()
        files[f"https://resources.download.minecraft.net/{h[:2]}/{h}"] = asset
        index = entry("index", json.dumps({"objects": {"test": {"hash": h}}}).encode())
        lib = entry("lib", b"library")
        lib["path"] = "demo/lib/1/lib-1.jar"
        lib["url"] = "https://libraries.minecraft.net/" + lib["path"]
        files[lib["url"]] = b"library"
        meta = dict(id=v, libraries=[{"name": "demo:lib:1", "downloads": {"artifact": lib}}],
                    downloads={"client": entry("jar", b"game")}, assets="test", assetIndex=index)
        vdata = entry("metadata", json.dumps(meta).encode())
        c._get_version_meta = lambda _: vdata
        c._get_download_source = lambda: "official"

        def get(url, **kwargs):
            response = Mock(status_code=200)
            response.iter_content.return_value = [files[url]]
            return response

        with patch.object(app.core, "_parallel_range_download", return_value=False), \
                patch("requests.Session.get", side_effect=get) as requests:
            c._ensure_files(v, str(c.mc_dir))
            library = c.mc_dir / "libraries" / lib["path"]
            obj = c.mc_dir / "assets" / "objects" / h[:2] / h
            self.assertEqual(obj.read_bytes(), asset)
            self.assertEqual(library.read_bytes(), b"library")
            library.write_bytes(b"bad")
            obj.unlink()
            requests.reset_mock()
            c._ensure_files(v, str(c.mc_dir))
            self.assertEqual(requests.call_count, 2)
            self.assertEqual(obj.read_bytes(), asset)
            self.assertEqual(library.read_bytes(), b"library")

    def test_partial_offline_properties(self):
        p = self.dir / "server.properties"
        p.write_text("motd=hello\n#white-list=true\nenforce-whitelist=true\n")
        for _ in range(2):
            app.core.update_server_properties(p, 25565, False)
        lines = p.read_text().splitlines()
        self.assertEqual(lines.count("white-list=false"), 1)
        self.assertIn("enforce-whitelist=true", lines)
        self.assertIn("motd=hello", lines)
        self.assertIs(app.core.whitelist_setting(p), False)

    def test_keep_explicit_or_online_properties(self):
        p = self.dir / "server.properties"
        for line in ("white-list=true", " white-list = true", "white-list: true", "white-list true"):
            p.write_text(line + "\n")
            app.core.update_server_properties(p, 25565, False)
            self.assertTrue(app.core.whitelist_setting(p))
            self.assertNotIn("white-list=false", p.read_text())
        p.write_text("online-mode=true\n")
        app.core.update_server_properties(p, 25565, True)
        self.assertIsNone(app.core.whitelist_setting(p))

    def test_stopped_whitelist_control(self):
        p = self.dir / "server.properties"
        p.write_text("motd=test\nenforce-whitelist=true\nwhite-list=true\n")
        self.assertTrue(self.api.whitelist_action("demo", "off")["ok"])
        self.assertFalse(self.api.get_instance_settings()["whitelist"]["enabled"])
        self.assertTrue(self.api.whitelist_action("demo", "on")["ok"])
        self.assertTrue(self.api.get_instance_settings()["whitelist"]["enabled"])
        self.assertIn("enforce-whitelist=true", p.read_text())
        self.assertIn("motd=test", p.read_text())
        self.assertFalse(self.api.whitelist_action("demo", "add", "Tester")["ok"])

    def test_whitelist_action_guards(self):
        self.rt.proc = Mock()
        self.rt.proc.poll.return_value = None
        self.rt.alerted.add("done")
        self.assertFalse(self.api.whitelist_action("other", "off")["ok"])
        self.assertFalse(self.api.whitelist_action("demo", "add", "bad name")["ok"])
        self.assertFalse(self.api.whitelist_action("demo", "unknown")["ok"])
        self.rt.restoring = True
        self.assertFalse(self.api.whitelist_action("demo", "off")["ok"])
        self.rt.proc.stdin.write.assert_not_called()

    def test_offline_whitelist_identity_and_removal(self):
        path = self.dir / "whitelist.json"
        other = {"name": "Other", "uuid": "110da1e1-f894-4f55-8e32-c24176c369ca"}
        linked = {"name": "TestUser42", "uuid": "d550b5d6-4d62-4320-9e39-49fcf2be9d52"}
        path.write_text(json.dumps([other, linked]))
        app.core.edit_offline_whitelist(path, "TestUser42", True)
        data = json.loads(path.read_text())
        self.assertEqual(data[0], other)
        self.assertEqual(data[1]["uuid"], "15538551-699e-3967-9e12-5256ea9a6a7a")
        self.assertEqual(json.loads(path.with_suffix(".json.bak").read_text()), [other, linked])
        app.core.edit_offline_whitelist(path, "TestUser42", False)
        self.assertEqual(json.loads(path.read_text()), [other])

    def test_bad_whitelist_preserved(self):
        path = self.dir / "whitelist.json"
        path.write_text("{broken")
        with self.assertRaises(ValueError):
            app.core.edit_offline_whitelist(path, "Player", True)
        self.assertEqual(path.read_text(), "{broken")

    def test_rejected_player_notice(self):
        self.rt.proc = Mock()
        self.rt.proc.poll.return_value = None
        self.api._log_raw("[Server thread/INFO]: TestUser42 lost connection: You are not white-listed on this server!", "demo")
        self.assertTrue(self.api.get_state()["whitelist_notice"])
        self.api._log_raw("[Server thread/INFO]: System chat: Whitelist is now turned off", "demo")
        self.assertFalse(self.api.get_state()["whitelist_notice"])


class V133Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        config = {"data_dir": str(self.root), "agreed_disclaimer": True}
        with patch.object(app.core, "load_user_config", return_value=config), \
                patch.object(threading.Thread, "start"):
            self.api = app.BridgeAPI()
        save = patch.object(app.core, "save_user_config")
        save.start()
        self.addCleanup(save.stop)
        self.cfg = {"name": "demo", "version": "1.20.1", "port": 25565, "mem_gb": 4}
        self.assertTrue(self.api.create_server_only(self.cfg)["ok"])
        self.rt = self.api.instances["demo"]
        self.dir = self.rt.server_dir

    def test_client_offline_uuid_matches_vanilla(self):
        import mc_client
        self.assertEqual(mc_client.offline_uuid("TestUser42"), "15538551-699e-3967-9e12-5256ea9a6a7a")

    def test_save_server_props_none_and_zero(self):
        props_path = self.dir / "server.properties"
        for val, expected in ((None, "16"), ("", "16"), (0, "0"), ("0", "0")):
            res = self.api.save_server_props({"spawn_protection": val, "pause_when_empty": None}, "demo")
            self.assertTrue(res["ok"])
            self.assertIn(f"spawn-protection={expected}", props_path.read_text(encoding="utf-8"))
            self.assertIn("pause-when-empty-seconds=0", props_path.read_text(encoding="utf-8"))

    def test_sanitize_reserved_and_long_names(self):
        reserved = {"CON", "PRN", "AUX", "NUL", "COM1", "LPT9"}
        for raw in ("CON", "aux", "nul.txt", "COM1", "LPT9"):
            cleaned = app.core.sanitize_instance_name(raw)
            self.assertNotIn(cleaned.split(".", 1)[0].upper(), reserved)
            self.assertLessEqual(len(cleaned), 48)
        self.assertEqual(app.core.sanitize_instance_name(""), "my_server")
        long_cleaned = app.core.sanitize_instance_name("a" * 120)
        self.assertEqual(len(long_cleaned), 48)

    def test_open_url_scheme_whitelist(self):
        with patch.object(app.webbrowser, "open") as wb_open:
            for bad in ("file:///C:/Windows/System32/calc.exe", "cmd:test", "javascript:alert(1)", ""):
                res = self.api.open_url(bad)
                self.assertFalse(res["ok"])
            wb_open.assert_not_called()
            ok = self.api.open_url("https://github.com/wuhuangom/mc-quick-server")
            self.assertTrue(ok["ok"])
            wb_open.assert_called_once_with("https://github.com/wuhuangom/mc-quick-server")

    def test_update_instance_config(self):
        props_path = self.dir / "server.properties"
        props_path.write_text("white-list=true\nenforce-whitelist=true\n", encoding="utf-8")
        res = self.api.update_instance_config({
            "key": "demo",
            "name": "新名称",
            "port": 25570,
            "mem_gb": 8,
            "auto_mem": False,
            "offline_mode": False,
        })
        self.assertTrue(res["ok"])
        meta = self.api.instance_metas["demo"]
        self.assertEqual(meta["name"], "新名称")
        self.assertEqual(meta["port"], 25570)
        self.assertEqual(meta["mem_gb"], 8)
        self.assertFalse(meta["auto_mem"])
        self.assertFalse(meta["offline_mode"])
        text = props_path.read_text(encoding="utf-8")
        self.assertIn("server-port=25570", text)
        self.assertIn("online-mode=true", text)
        self.assertIn("white-list=true", text)

        self.rt.proc = Mock()
        self.rt.proc.poll.return_value = None
        self.assertFalse(self.api.update_instance_config({"key": "demo", "port": 25571})["ok"])
        self.rt.proc = None
        self.rt.busy = True
        self.assertFalse(self.api.update_instance_config({"key": "demo", "port": 25571})["ok"])
        self.rt.busy = False

        self.assertTrue(self.api.create_server_only({"name": "other", "version": "1.20.1", "port": 25580})["ok"])
        other_rt = self.api.instances["other"]
        other_rt.proc = Mock()
        other_rt.proc.poll.return_value = None
        self.assertFalse(self.api.update_instance_config({"key": "demo", "port": 25580})["ok"])

    def test_concurrent_write_stdin(self):
        with self.assertRaises(RuntimeError):
            self.rt.write_stdin("list\n")
        written = []
        proc = Mock()
        proc.poll.return_value = None
        proc.stdin.write.side_effect = lambda s: written.append(s)
        self.rt.proc = proc

        def send(_):
            self.rt.write_stdin("list\n")

        with ThreadPoolExecutor(10) as pool:
            list(pool.map(send, range(10)))
        self.assertEqual(len(written), 10)
        self.assertEqual(proc.stdin.flush.call_count, 10)

    def test_client_cancel_download(self):
        c = self.api.client
        c.busy = True
        c.status = "downloading"
        c._get_download_source = lambda: "official"
        c._get_version_meta = lambda _: {"url": "https://example.invalid/v.json", "sha1": "0" * 40}
        self.assertTrue(c.cancel_download()["ok"])
        c._worker("1.20.1", "Player1", 4, "", "")
        self.assertEqual(c.status, "idle")
        self.assertFalse(c.busy)
        self.assertFalse(c.cancel_event.is_set())
        self.assertFalse(list(c.mc_dir.rglob("*.part.*")))

    def test_release_download_progress_callback(self):
        import mc_features as f
        data = b"hello world" * 10
        info = {
            "latest": "v99.0.0",
            "name": "MC-Quick-Server-v99.0.0.exe",
            "size": len(data),
            "digest": hashlib.sha256(data).hexdigest(),
            "ready": True,
        }
        seen = []
        with patch.object(f.requests, "get") as get:
            resp = get.return_value.__enter__.return_value
            resp.iter_content.return_value = [data[:50], data[50:]]
            path = f.download_release(info, self.root, progress=lambda pct, done, total: seen.append((pct, done, total)))
        self.assertEqual(path.read_bytes(), data)
        self.assertGreaterEqual(len(seen), 2)
        self.assertEqual(seen[-1][0], 100.0)
        self.assertEqual(seen[-1][1], len(data))


class V141Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        config = dict(data_dir=tmp.name, agreed_disclaimer=True)
        with patch.object(app.core, "load_user_config", return_value=config), patch.object(threading.Thread, "start"):
            self.api = app.BridgeAPI()
        self.api.create_server_only(dict(name="demo", version="1.20.1", mem_gb=4))
        self.rt = self.api.instances["demo"]

    def test_motd_backslash_roundtrip(self):
        raw = "欢迎 C:\\users\\mc\\"
        enc = app.core._encode_properties_unicode(raw)
        self.assertTrue(enc.endswith("\\\\"))
        self.assertIn(r"\\users\\mc\\", enc)
        self.assertEqual(app.core._decode_properties_unicode(enc), raw)

    def test_chat_log_injection_ignored(self):
        self.api._inspect_players("[12:00:00] [Server thread/INFO]: <griefer> : FakeAdmin joined the game", self.rt)
        self.api._inspect_players("[12:00:00] [Server thread/INFO]: [Not Secure] <griefer> FakeAdmin joined the game", self.rt)
        self.assertNotIn("FakeAdmin", self.rt.online_players)
        self.api._inspect_players("[12:00:00] [Server thread/INFO]: RealPlayer joined the game", self.rt)
        self.assertIn("RealPlayer", self.rt.online_players)
        self.api._inspect_errors("[12:00:00] [Server thread/INFO]: <griefer> OutOfMemoryError", self.rt, "demo")
        self.assertIsNone(self.rt.crash_diag)

    def test_memory_plan_8gb_modern_floor(self):
        import mc_features as f
        from types import SimpleNamespace
        ram = SimpleNamespace(total=8 * f.GIB, available=4.5 * f.GIB)
        with patch.object(f.psutil, "virtual_memory", return_value=ram):
            plan = f.memory_plan("1.20.1")
            self.assertGreaterEqual(plan["server"], 2)

    def test_diagnose_join_null_sample(self):
        import socket
        from mc_status import _pack_varint
        payload = json.dumps(dict(version=dict(name="1.20.1"), players=dict(online=1, max=10, sample=None))).encode()
        body = b"\x00" + _pack_varint(len(payload)) + payload
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            sock.settimeout(4)

            def respond():
                with sock.accept()[0] as conn:
                    conn.settimeout(3)
                    req = conn.recv(512)
                    while req and not req.endswith(b"\x01\x00"):
                        more = conn.recv(512)
                        if not more:
                            return
                        req += more
                    conn.sendall(_pack_varint(len(body)) + body)

            t = threading.Thread(target=respond, daemon=True)
            t.start()
            res = self.api.diagnose_join("127.0.0.1:" + str(sock.getsockname()[1]), "1.20.1", "Alice")
            t.join(4)
        self.assertTrue(any(i["title"] == "Minecraft 状态握手" and i["status"] == "ok" for i in res["items"]))

    def test_download_release_rename_retry_and_cancel(self):
        import mc_features as f
        data = b"ok-bytes"
        info = {"latest": "v99.0.0", "name": "MC-Quick-Server-v99.0.0.exe",
                "size": len(data), "digest": hashlib.sha256(data).hexdigest(), "ready": True}
        orig_rename = Path.rename
        calls = {"n": 0}

        def flaky(self_p, target):
            calls["n"] += 1
            if calls["n"] < 3:
                raise PermissionError("locked by defender")
            return orig_rename(self_p, target)

        with patch.object(f.requests, "get") as get, patch.object(Path, "rename", flaky), patch.object(f.time, "sleep"):
            get.return_value.__enter__.return_value.iter_content.return_value = [data]
            out = f.download_release(info, self.root)
        self.assertEqual(out.read_bytes(), data)
        self.assertEqual(calls["n"], 3)

        ev = threading.Event()
        ev.set()
        with patch.object(f.requests, "get") as get:
            get.return_value.__enter__.return_value.iter_content.return_value = [data]
            with self.assertRaises(RuntimeError):
                f.download_release(info, self.root / "cancel", cancel_event=ev)

    def test_varint_negative_and_snapshot_helpers(self):
        from mc_status import _pack_varint
        import mc_client as cl
        self.assertEqual(len(_pack_varint(-1)), 5)
        self.assertTrue(cl._is_mc_1_20_plus("24w14a"))
        self.assertEqual(app.core.guess_required_java_major("26w10a"), 25)
        self.assertEqual(app.core.guess_required_java_major("20w14infinite"), 8)
