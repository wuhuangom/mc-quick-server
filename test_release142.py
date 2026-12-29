"""v1.4.2 regressions. All server/client files live under temporary roots."""
import json
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

import mc_manifest
import mc_storage
import mc_webview_app as app
import test_regressions as previous


class ReleaseTests(unittest.TestCase):
    setUp = previous.RegressionTests.setUp
    run_sync = previous.RegressionTests.run_sync
    backup = previous.RegressionTests.backup

    def import_source(self, name="source"):
        path = self.root / name
        path.mkdir(parents=True)
        (path / "level.dat").write_bytes(self.original)
        return path

    def external(self):
        (self.dir / "mc_instance.json").unlink()
        (self.dir / "server.properties").write_text("server-port=25599\nonline-mode=true\n")
        self.api._reload_instances(True)

    def test_import_delete_archive(self):
        (self.world / "old").write_bytes(b"unique")
        result = self.api.import_world_save(str(self.import_source()))
        self.assertEqual(self.api.list_backups()["items"][0]["kind"], "导入前")
        path = Path(self.api.delete_instance("demo")["archive"]) / result["backup_name"]
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.read("world/old"), b"unique")

    def test_legacy_import_preserved(self):
        self.import_source("servers/demo/world_backup_old")
        archive = Path(self.api.delete_instance("demo")["archive"])
        self.assertTrue(list(archive.glob("pre_import*.zip")))

    def test_import_ambiguous(self):
        self.import_source("saves/one")
        self.import_source("saves/world")
        self.assertFalse(self.api.import_world_save(str(self.root / "saves"))["ok"])
        self.assertFalse(list(self.backups.iterdir()))

    def test_import_archive_failure(self):
        with patch.object(mc_storage, "archive", side_effect=OSError("disk full")):
            self.assertFalse(self.api.import_world_save(str(self.import_source()))["ok"])
        self.assertEqual(self.level.read_bytes(), self.original)

    def test_custom_map_roundtrip(self):
        (self.dir / "server.properties").write_text("level-name=Map2\n")
        custom = self.import_source("servers/demo/Map2")
        (custom / "marker").touch()
        name = self.backup()
        (custom / "marker").unlink()
        self.run_sync(self.api.restore_backup, name)
        self.assertTrue((custom / "marker").exists())
        self.assertFalse((self.world / "marker").exists())

    def test_import_custom_map(self):
        (self.dir / "server.properties").write_text("level-name=Other\n")
        result = self.api.import_world_save(str(self.import_source()))
        self.assertEqual(Path(result["target"]), self.dir / "Other")
        self.assertTrue(self.level.exists())

    def test_unsafe_map_rejected(self):
        for value in ("../bad", "backups", "D:/temp", ".", "logs"):
            (self.dir / "server.properties").write_text("level-name=" + value)
            self.assertFalse(self.api.backup_world()["ok"])

    def test_external_preserves_properties(self):
        self.external()
        self.assertTrue(self.api.save_server_props({"difficulty": "hard"})["ok"])
        text = (self.dir / "server.properties").read_text()
        self.assertIn("server-port=25599", text)
        self.assertIn("online-mode=true", text)

    def test_jar_version_detection(self):
        with zipfile.ZipFile(self.dir / "server.jar", "w") as z:
            z.writestr("version.json", '{"id":"1.20.1"}')
        self.external()
        row = self.api.get_state()["instances"][0]
        self.assertEqual(row["version"], "1.20.1")
        self.assertTrue(row["custom_core"])

    def test_manual_version(self):
        self.external()
        self.api.update_instance_config(dict(key="demo", version="1.20.1"))
        self.assertEqual(app.core.read_instance_meta(self.dir)["version"], "1.20.1")

    def test_custom_core_reopen(self):
        source = self.root / "custom.jar"
        source.write_bytes(b"custom")
        self.api.use_scanned_jar(str(source))
        with patch.object(app.core, "find_local_javas", side_effect=RuntimeError("test stop")):
            self.run_sync(self.api.start_server, dict(self.cfg, key="demo"))
        self.api._reload_instances(True)
        self.assertTrue(self.api.instance_metas["demo"]["custom_core"])
        source.unlink()
        with patch.object(threading.Thread, "start"):
            self.api.start_server(dict(self.cfg, key="demo"))
        self.assertEqual(Path(self.rt.deploy_jar), self.dir / "server.jar")

    def test_replace_requires_confirmation(self):
        (self.dir / "server.jar").write_bytes(b"old")
        source = self.root / "new.jar"
        source.write_bytes(b"new")
        self.api.use_scanned_jar(str(source))
        self.assertTrue(self.api.start_server(dict(self.cfg, key="demo"))["confirm_core"])
        with patch.object(app.core, "find_local_javas", side_effect=RuntimeError("test stop")):
            self.run_sync(self.api.start_server, dict(self.cfg, key="demo", confirm_core=True))
        self.assertEqual(next((self.backups / "cores").glob("*.jar")).read_bytes(), b"old")
        self.assertEqual((self.dir / "server.jar").read_bytes(), b"new")

    def test_switch_official(self):
        (self.dir / "server.jar").write_bytes(b"custom")
        self.api._reload_instances(True)
        self.assertTrue(self.api.update_instance_config(dict(key="demo", use_official=True))["ok"])
        self.assertFalse((self.dir / "server.jar").exists())
        self.assertEqual(next((self.backups / "cores").glob("*.jar")).read_bytes(), b"custom")

    def test_bad_restore_no_secondary_error(self):
        path = self.backups / "bad.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("world/level.dat", b"bad")
        self.api._restore_worker(self.rt, path, self.api.instance_metas["demo"])
        self.assertFalse(self.rt.restoring)
        self.assertIn("失败", self.rt.backup_status)

    def test_chat_not_save_ack(self):
        proc = self.rt.proc = Mock()
        proc.poll.return_value = None
        proc.stdin.write.side_effect = lambda _: self.rt.add_log("[Server thread/INFO]: <Steve> Saved the game")
        with patch.object(app.time, "monotonic", side_effect=[0, 31]):
            self.run_sync(self.api.backup_world)
        self.assertFalse(list(self.backups.iterdir()))
        proc.stdin.write.assert_called_with("save-on\n")

    def test_corrupt_meta(self):
        app.core.write_instance_meta(self.dir, dict(port="oops", mem_gb=None, auto_backup_mins=[], gamerules=4))
        self.api._reload_instances(True)
        self.assertEqual(self.api.get_state()["cur_port"], 25565)
        self.assertEqual(self.api.get_instance_settings()["auto_backup_mins"], 0)

    def test_auto_isolation(self):
        self.api.create_server_only(dict(self.cfg, name="other"))
        for key, rt in self.api.instances.items():
            rt.proc = Mock()
            rt.proc.poll.return_value = None
            rt.alerted.add("done")
            rt.last_auto_backup_ts = 1
            self.api.instance_metas[key]["auto_backup_mins"] = 1 if key == "other" else "bad"
        with patch.object(self.api, "_queue_backup", return_value={"ok": True}) as queue:
            self.api._auto_backup_tick(100)
            queue.assert_called_once_with("other", "auto_world", True)

    def test_config_rollback(self):
        props = self.dir / "server.properties"
        props.write_bytes(b"server-port=25565\r\n")
        with patch.object(app.core, "write_instance_meta", side_effect=PermissionError("locked")):
            self.assertFalse(self.api.update_instance_config(dict(key="demo", port=25588))["ok"])
            self.assertFalse(self.api.save_server_props({"difficulty": "hard"})["ok"])
        self.assertEqual(self.api.get_state()["cur_port"], 25565)
        self.assertEqual(props.read_bytes(), b"server-port=25565\r\n")
        self.assertNotIn("props", self.api.instance_metas["demo"])

    def test_cache_cleanup(self):
        java = self.api.runtime_root / ".mc-jre-abc/java.zip.part"
        java.parent.mkdir(parents=True)
        java.touch()
        (self.dir / "server.jar.part").touch()
        self.assertEqual(self.api.clear_download_cache()["count"], 2)
        self.assertTrue(self.level.exists())

    def test_failed_client_thread(self):
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("limit")):
            self.assertFalse(self.client.launch_offline("1.20.1", "Steve")["ok"])
        self.assertFalse(self.client.busy)
        self.assertTrue(self.api.shutdown_gracefully(0))

    def test_cached_installed_json(self):
        folder = self.client.mc_dir / "versions/a"
        folder.mkdir(parents=True)
        (folder / "a.json").write_text('{"id":"a"}')
        self.client.get_state()
        self.client._next_scan = 0
        with patch.object(Path, "read_text", side_effect=AssertionError("duplicate read")):
            self.assertEqual(len(self.client.get_state()["installed_details"]), 1)

    def test_invalid_addresses(self):
        for address in ("localhost:0", "host:", "host:65536", "a/b", "127.0.0.256", "x@y", "host:1#"):
            self.assertFalse(self.api.validate_address(address)["ok"])
            self.assertFalse(self.client.launch_offline("1.20.1", "Steve", auto_join_addr=address)["ok"])

    def test_address_normalization(self):
        self.assertEqual(self.api.validate_address("[::1]")["address"], "[::1]:25565")
        self.assertEqual(self.api.validate_address("localhost:25566")["address"], "localhost:25566")

    def test_cancel_one(self):
        with patch.object(threading.Thread, "start"):
            self.api.start_server(dict(self.cfg, key="demo"))
            self.api.start_server(dict(self.cfg, name="other", port=25566))
        self.assertTrue(self.api.cancel_deploy("demo")["ok"])
        self.assertFalse(self.api.instances["other"].deploy_cancel.is_set())
        self.api._deploy_worker("demo", "1.20.1", self.dir, 25565, 4, True)
        self.assertFalse(self.rt.busy)
        self.assertIn("取消", self.rt.progress_text)

    def test_manifest_fallback(self):
        sources = [("bad", "bad"), ("good", "good")]
        entry = dict(id="1.20.1", url="https://example.invalid/v.json")
        with patch.object(mc_manifest, "cache_file", return_value=self.root / "cache"), patch.object(
                app.core, "http_get_json", side_effect=lambda url, timeout: {"versions": [entry]} if url == "good" else {}):
            self.assertEqual(mc_manifest.fetch("auto", sources), ([entry], "good"))
            self.assertEqual(mc_manifest.cached("auto"), [entry])

    def test_parallel_limits(self):
        self.assertLess(app.core.range_workers("https://test.invalid", 4*1024**2, 32), 32)

    def test_memory_batch(self):
        app.core.write_start_bat(self.dir, Path("java.exe"), "server.jar", 6)
        self.assertIn(b"-Xms1G -Xmx6G", next(self.dir.glob("*.bat")).read_bytes())
