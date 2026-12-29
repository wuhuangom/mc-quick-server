"""v1.3.1 regression tests using disposable data and a loopback HTTP server."""
import gzip
import os
import tempfile
import threading
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import mc_webview_app as app
import mc_quick_server as core


class StabilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "中文 测试"
        self.root.mkdir()
        env = patch.dict(os.environ, APPDATA=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        core.save_user_config({"data_dir": str(self.root), "agreed_disclaimer": True})

        with patch.object(threading.Thread, "start"):
            self.api = app.BridgeAPI()
        self.cfg = dict(name="demo", version="1.20.1")
        self.api.create_server_only(self.cfg)
        self.rt = self.api.instances["demo"]
        self.dir = self.rt.server_dir

    def test_config_replacement_failure(self):
        before = core.load_user_config()
        with patch.object(Path, "replace", side_effect=PermissionError()):
            result = self.api.confirm_setup_dir(str(self.root / "second"))
        self.assertFalse(result["ok"])
        self.assertEqual(core.load_user_config(), before)
        self.assertIs(self.api.instances["demo"], self.rt)

    def test_shutdown_timeout_and_recovery(self):
        self.rt.proc = Mock()
        self.rt.proc.poll.return_value = None
        self.assertFalse(self.api.shutdown_gracefully(0))
        self.rt.proc.stdin.write.assert_called_once_with("stop\n")
        self.assertFalse(self.api._exiting)
        self.rt.proc = None
        self.assertTrue(self.api.shutdown_gracefully())
        self.assertFalse(self.api.start_server(dict(self.cfg, key="demo"))["ok"])

    def test_busy_shutdown(self):
        for obj, name in [(self.rt, "restoring"), (self.rt, "backing_up"),
                          (self.api.client, "busy"), (self.api, "_downloading_update")]:
            setattr(obj, name, True)
            self.assertFalse(self.api.shutdown_gracefully(0))
            self.assertFalse(self.api.cancel_event.is_set())
            setattr(obj, name, False)

    def test_cleanup(self):
        keep = self.dir / "world" / "region.part.1"
        keep.parent.mkdir()
        keep.write_bytes(b"world")
        stale = self.dir / "server.jar.part.1"
        stale.write_bytes(b"partial")
        self.rt.busy = True
        self.assertFalse(self.api.clear_download_cache()["ok"])
        self.rt.busy = False
        self.assertEqual(self.api.clear_download_cache()["count"], 1)
        self.assertFalse(stale.exists())
        self.assertTrue(keep.is_file())

    def test_import_failure_then_success(self):
        src = self.root / "new"
        src.mkdir()
        dst = self.dir / "world"
        dst.mkdir()
        (dst / "level.dat").write_bytes(b"old")
        (src / "level.dat").write_bytes(b"broken")
        self.assertFalse(self.api.import_world_save(str(src))["ok"])
        self.assertFalse(self.api.import_world_save(str(dst))["ok"])
        level = gzip.compress(b"\x0a\x00\x00\x0a\x00\x04Data\x00\x00")
        (src / "level.dat").write_bytes(level)
        with patch.object(core.shutil, "copytree", side_effect=OSError("full")):
            self.assertFalse(self.api.import_world_save(str(src))["ok"])
        self.assertEqual((dst / "level.dat").read_bytes(), b"old")
        result = self.api.import_world_save(str(src))
        self.assertTrue(result["ok"])
        self.assertEqual((dst / "level.dat").read_bytes(), level)
        with zipfile.ZipFile(self.dir / "backups" / result["backup_name"]) as backup:
            self.assertIsNone(backup.testzip())
            self.assertEqual(backup.read("world/level.dat"), b"old")

    def test_download_truncated_and_retry(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "4")
                self.end_headers()
                self.wfile.write(b"ab" if self.path == "/partial" else b"abcd")

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            runner = threading.Thread(target=server.serve_forever, daemon=True)
            runner.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                dest = self.dir / "server.jar"
                dest.write_bytes(b"old")
                with patch.object(core, "_parallel_range_download", return_value=False):
                    with self.assertRaises(RuntimeError):
                        core.download_file_with_fallback([base+"/partial"], dest, Mock(), Mock())
                    self.assertEqual(dest.read_bytes(), b"old")
                    core.download_file_with_fallback([base+"/retry"], dest, Mock(), Mock())
                    self.assertEqual(dest.read_bytes(), b"abcd")
                    self.assertFalse(list(self.dir.glob("*.part.*")))
            finally:
                server.shutdown()

    def test_low_disk(self):
        with patch.object(core.shutil, "disk_usage", return_value=Mock(free=50)):
            with self.assertRaises(OSError):
                core.check_space(self.dir, 100)
            self.assertEqual(self.api.disk_info()["free"], 0)

    def test_java_installer_shared(self):
        def download(urls, dest, *args, **kwargs):
            with zipfile.ZipFile(dest, "w") as z:
                z.writestr("jdk/bin/java.exe", b"demo")

        root = self.api.runtime_root
        with patch.object(core, "find_local_javas", side_effect=lambda p: [(17, f) for f in p.rglob("java.exe")]), \
                patch.object(core, "resolve_java_download_urls", return_value=["test"]), \
                patch.object(core, "parse_java_major", return_value=17), \
                patch.object(core, "download_file_with_fallback", side_effect=download) as fetch:
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(lambda _: core.install_java(root, 17, Mock(), Mock()), range(2)))
            self.assertEqual(results[0], results[1])
            self.assertEqual(fetch.call_count, 1)

    def test_previous_selection(self):
        self.api.create_server_only(dict(self.cfg, name="second"))
        core.save_user_config(dict(self.api.user_cfg, last_instance="second"))
        with patch.object(threading.Thread, "start"):
            self.assertEqual(app.BridgeAPI().active_key, "second")

    def test_deploy_path_snapshot(self):
        self.api.custom_target = "demo"
        self.api.custom_jar = "demo.jar"
        self.api.custom_java = "java.exe"
        with patch.object(threading.Thread, "start"):
            self.api.create_server_only(dict(self.cfg, name="other"))
            self.api.start_server(dict(self.cfg, name="other", key="other"))
            self.assertEqual(self.api.instances["other"].deploy_jar, "")
            self.api.clear_custom_paths()
            self.assertEqual(self.api.instances["other"].deploy_java, "java.exe")
