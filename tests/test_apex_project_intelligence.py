import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from apex.project_intelligence import LocalPreviewInspector, ProjectIndexer
from apex.workspace_tools import ToolError


class PreviewHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/redirect":
            self.send_response(302); self.send_header("Location", "http://example.com/"); self.end_headers(); return
        body = b"<html><head><title>Local App</title></head><body><h1>Dashboard</h1><a href='/docs'>Docs</a></body></html>"
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *args):
        pass


class ProjectIndexerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_index_records_hash_language_and_python_symbols_without_source(self):
        (self.root / "main.py").write_text("class Engine:\n    def run(self): pass\n", encoding="utf-8")
        result = ProjectIndexer(self.root).build()
        self.assertEqual(result["file_count"], 1)
        self.assertEqual(result["files"][0]["language"], "Python")
        self.assertIn("Engine", [x["name"] for x in result["files"][0]["symbols"]])
        self.assertEqual(result["source_contents_persisted"], False)
        self.assertEqual(len(result["files"][0]["sha256"]), 64)

    def test_index_skips_secrets_virtualenv_and_binary_files(self):
        (self.root / ".env").write_text("TOKEN=secret", encoding="utf-8")
        (self.root / "secrets.json").write_text("{}", encoding="utf-8")
        (self.root / "image.png").write_bytes(b"\x89PNG\x00")
        (self.root / ".venv").mkdir(); (self.root / ".venv" / "ignored.py").write_text("pass")
        (self.root / "ok.py").write_text("pass")
        result = ProjectIndexer(self.root).build()
        self.assertEqual([x["path"] for x in result["files"]], ["ok.py"])
        self.assertGreaterEqual(result["skipped"]["secret"], 2)

    def test_index_skips_cloud_credential_directories_and_common_token_files(self):
        (self.root / ".aws").mkdir()
        (self.root / ".aws" / "config").write_text("aws_access_key_id=private", encoding="utf-8")
        (self.root / ".kube").mkdir()
        (self.root / ".kube" / "config").write_text("token: private", encoding="utf-8")
        (self.root / ".npmrc").write_text("//registry.npmjs.org/:_authToken=private", encoding="utf-8")
        (self.root / "token.json").write_text('{"token":"private"}', encoding="utf-8")
        (self.root / "main.py").write_text("print('safe')", encoding="utf-8")
        result = ProjectIndexer(self.root).build()
        self.assertEqual([item["path"] for item in result["files"]], ["main.py"])
        self.assertGreaterEqual(result["skipped"]["secret"], 2)

    def test_index_rejects_missing_or_non_directory_workspace(self):
        with self.assertRaises((FileNotFoundError, ToolError)):
            ProjectIndexer(self.root / "missing")


class LocalPreviewInspectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), PreviewHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close(); cls.thread.join(timeout=2)

    def test_inspects_local_html_title_heading_and_link(self):
        result = LocalPreviewInspector().inspect(self.base + "/")
        self.assertTrue(result["ok"])
        self.assertEqual(result["title"], "Local App")
        self.assertEqual(result["headings"], ["Dashboard"])
        self.assertEqual(result["links"], ["/docs"])
        self.assertFalse(result["browser_automation"])

    def test_rejects_non_loopback_and_credentials(self):
        inspector = LocalPreviewInspector()
        with self.assertRaises(ToolError): inspector.inspect("http://example.com:80")
        with self.assertRaises(ToolError): inspector.inspect("http://user:pass@127.0.0.1:80")

    def test_redirect_is_not_followed(self):
        result = LocalPreviewInspector().inspect(self.base + "/redirect")
        self.assertFalse(result["ok"])
        self.assertIn("Redirects are not followed", result["error"])


    def test_preview_bypasses_configured_http_proxy_for_loopback(self):
        import os
        from unittest.mock import patch
        env = {
            "HTTP_PROXY": "http://127.0.0.1:1",
            "http_proxy": "http://127.0.0.1:1",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "https_proxy": "http://127.0.0.1:1",
            "NO_PROXY": "",
            "no_proxy": "",
        }
        with patch.dict(os.environ, env):
            result = LocalPreviewInspector().inspect(self.base + "/")
        self.assertTrue(result["ok"], result)

    def test_requires_explicit_port(self):
        with self.assertRaises(ToolError): LocalPreviewInspector().inspect("http://localhost/")


if __name__ == "__main__":
    unittest.main()
