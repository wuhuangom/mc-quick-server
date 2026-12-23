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
