"""Offline desktop feature tests. No real worlds, network services or release downloads."""
import hashlib
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import mc_features as f
import mc_webview_app as app
from mc_status import _pack_varint


class DesktopFeatures(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        config = dict(data_dir=tmp.name, agreed_disclaimer=True)
        with patch.object(app.core, "load_user_config", return_value=config), patch.object(threading.Thread, "start"):
            self.api = app.BridgeAPI()
        self.api.create_server_only(dict(name="demo", version="1.20.1", mem_gb=0))
        self.rt = self.api.instances["demo"]

    def test_numeric_versions(self):
        self.assertGreater(f.version_tuple("v1.10"), f.version_tuple("1.9.9"))
        self.assertEqual(f.version_tuple("1.3"), f.version_tuple("v1.3.0"))
        with self.assertRaises(ValueError):
            f.version_tuple("v1.4.0-rc1")

    def test_release_guards(self):
        with patch.object(f.requests, "get") as get:
            response = get.return_value
            response.json.return_value = {"tag_name": "v1.2"}
            self.assertFalse(self.api.check_update()["newer"])
            response.json.return_value = {"tag_name": "v1.4.0", "prerelease": True}
            self.assertFalse(self.api.check_update()["ok"])
            response.json.return_value = {"tag_name": "v1.4.0"}
            self.assertFalse(self.api.check_update()["ready"])
            response.status_code = 429
            self.assertFalse(self.api.check_update()["ok"])
            get.side_effect = f.requests.Timeout
            self.assertFalse(self.api.check_update()["ok"])

    def test_verified_download_and_corruption(self):
        data = b"demo"
        asset = {"name": "MC-Quick-Server-v1.4.0.exe", "size": len(data),
                 "digest": "sha256:" + hashlib.sha256(data).hexdigest()}
        with patch.object(f.requests, "get") as get:
            get.return_value.json.return_value = {"tag_name": "v1.4.0", "assets": [asset]}
            info = self.api.check_update()
            self.assertTrue(info["ready"])
            response = get.return_value.__enter__.return_value
            for invalid in (b"bad!", b"b", b"baddata"):
                response.iter_content.return_value = [invalid]
                with self.assertRaises(ValueError):
                    f.download_release(info, self.root)
                self.assertFalse(list(self.root.glob("*.part")))
                self.assertFalse(list(self.root.glob("*.exe")))
            response.iter_content.return_value = [data]
            path = f.download_release(info, self.root)
            self.assertEqual(path.read_bytes(), data)
            path.write_bytes(b"kept")
            with self.assertRaises(ValueError):
                f.download_release(info, self.root)
            self.assertEqual(path.read_bytes(), b"kept")

    def test_memory(self):
        ram = SimpleNamespace(total=16*f.GIB, available=10*f.GIB)
        with patch.object(f.psutil, "virtual_memory", return_value=ram):
            plan = f.memory_plan("1.20.4")
            self.assertLessEqual(plan["client"] + plan["server"], plan["budget"])
            self.assertLess(f.memory_plan("1.20.4", 5)["server"], plan["server"])
            self.assertTrue(f.memory_plan("1.20.4", 8)["low"])
            self.assertTrue(self.api.instance_metas["demo"]["auto_mem"])
            self.api.create_server_only(dict(name="manual", version="1.20.1", mem_gb=4))
            self.assertFalse(self.api.instance_metas["manual"]["auto_mem"])

    def test_process_and_world(self):
        world = self.rt.server_dir / "world"
        world.mkdir()
        (world / "demo").write_bytes(b"test")
        self.rt.proc = Mock(pid=os.getpid())
        self.rt.proc.poll.return_value = None
        self.rt.online_players.add("Alice")
        self.api.server_metrics()
        time.sleep(.15)
        m = self.api.server_metrics()
        self.assertGreater(m["rss"], 0)
        self.assertTrue(0 <= m["cpu"] <= 100)
        self.assertEqual((m["world"], m["players"]), (4, 1))
        self.rt.proc = None
        self.assertIsNone(self.api.server_metrics()["rss"])

    def test_tps_sample(self):
        proc = self.rt.proc = Mock(pid=123)
        proc.poll.return_value = None
        self.rt.alerted.add("done")
        ticks = iter([300, 399])
        proc.stdin.write.side_effect = lambda _: self.rt.add_log("[INFO]: The time is " + str(next(ticks)))
        with patch.object(app.time, "sleep"), patch.object(app.time, "monotonic", side_effect=[0,0,0,5,5,5]):
            self.assertEqual(self.api.sample_tps("demo")["tps"], 19.8)
        self.rt.proc = None
        self.assertFalse(self.api.sample_tps("demo")["ok"])

    def test_tps_unsupported(self):
        self.rt.proc = Mock(pid=321)
        self.rt.proc.poll.return_value = None
        self.rt.alerted.add("done")
        with patch.object(app.time, "monotonic", side_effect=[0,4]):
            self.assertFalse(self.api.sample_tps("demo")["ok"])

    def test_mc_handshake(self):
        payload = json.dumps(dict(version=dict(name="1.20.1"),
                                  players=dict(online=1, max=10, sample=[dict(name="Alice")]))).encode()
        body = b"\x00" + _pack_varint(len(payload)) + payload
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            sock.settimeout(4)

            def respond():
                with sock.accept()[0] as conn:
                    conn.settimeout(3)
                    request = conn.recv(512)
                    while request and not request.endswith(b"\x01\x00"):
                        more = conn.recv(512)
                        if not more:
                            return
                        request += more
                    conn.sendall(_pack_varint(len(body)) + body)

            worker = threading.Thread(target=respond, daemon=True)
            worker.start()
            result = self.api.diagnose_join("127.0.0.1:" + str(sock.getsockname()[1]), "1.21.1", "alice")
            worker.join(4)
        self.assertEqual([i["status"] for i in result["items"]], ["ok", "warn", "err"])

    def test_invalid_address(self):
        self.assertEqual(self.api.diagnose_join("bad:99999", "", "user")["items"][-1]["status"], "err")
