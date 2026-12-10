"""Loopback server boundary: only the expected Host may read, and pages cannot be framed."""
from functools import partial
import http.client
from pathlib import Path
import tempfile
import threading
import unittest

from .device_store import DeviceStore
from .public_labels import Catalog
from .public_tests import TestCatalog
from .serve import Workspace, WorkspaceServer


class ServeBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        handler = partial(Workspace, directory=Path(__file__).resolve().parent, catalog=Catalog(None, offline=True),
                          test_catalog=TestCatalog(None, offline=True), device=DeviceStore(Path(self.tmp.name) / "device.sqlite3"))
        self.server = WorkspaceServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get(self, path, host):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("GET", path, skip_host=True)
        conn.putheader("Host", host)
        conn.endheaders()
        response = conn.getresponse()
        response.read()
        conn.close()
        return response

    def test_rebound_host_cannot_read_the_web_root(self):
        for path in ("/demo.html", "/serve.py", "/labels.json"):
            self.assertEqual(self.get(path, "attacker.example:%d" % self.port).status, 403, path)

    def test_expected_host_reads_pages_that_refuse_framing(self):
        response = self.get("/demo.html", "127.0.0.1:%d" % self.port)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
        self.assertIn("frame-ancestors 'none'", response.getheader("Content-Security-Policy") or "")


if __name__ == "__main__":
    unittest.main()
