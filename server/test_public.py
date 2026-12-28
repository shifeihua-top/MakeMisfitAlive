"""Local checks for a fresh community instance. No production data or network."""
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

import server
from test_api import Client


class PublicMode(unittest.TestCase):
    def test_registration(self):
        with tempfile.TemporaryDirectory() as folder:
            db = os.path.join(folder, "test.db")
            with patch.dict(os.environ, {"MISFIT_ADMIN_PASSWORD": ""}):
                with self.assertRaises(ValueError):
                    server.init_db(db)
                server.init_db(db, public=True)
            conn = server.db_connect(db)
            try:
                self.assertEqual(0, conn.execute("SELECT COUNT(*) FROM admins").fetchone()[0])
            finally:
                conn.close()
            handler = server.make_handler(server.Backend(db), public_mode=True)
            with server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as httpd:
                thread = threading.Thread(target=httpd.serve_forever, daemon=True)
                thread.start()
                try:
                    client = Client(f"http://127.0.0.1:{httpd.server_port}")
                    self.assertEqual(404, client.req("GET", "/admin")[0])
                    self.assertEqual(404, client.req("POST", "/api/v1/activate", {})[0])
                    route = "/api/v1/public/register"
                    body = {"hardware_id": "synthetic-test-device"}
                    status, result = client.req("POST", route, body)
                    self.assertEqual(200, status)
                    self.assertEqual(409, client.req("POST", route, body)[0])
                    status, _ = client.req("GET", "/api/v1/social/feed", token=result["token"])
                    self.assertEqual(200, status)
                finally:
                    httpd.shutdown()
                    thread.join()


if __name__ == "__main__":
    unittest.main()
