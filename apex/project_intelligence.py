"""Bounded, local project inventory and loopback preview inspection for APEX.

This module indexes metadata only (paths, sizes, hashes, detected file types and
Python declarations). It never uploads source and never follows preview redirects.
"""
from __future__ import annotations

import ast
import hashlib
import ipaddress
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from apex.workspace_tools import ToolError, _is_sensitive_relative_path


SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", ".venv", "venv", "node_modules",
             "dist", "build", ".next", ".idea", ".vscode", "coverage", ".pytest_cache",
             ".ssh", ".aws", ".azure", ".gnupg", ".kube", ".docker", ".apex-backups"}
TEXT_SUFFIXES = {".py", ".js", ".jsx", ".ts", ".tsx", ".html", ".css", ".json",
                 ".toml", ".yaml", ".yml", ".md", ".txt", ".java", ".kt", ".cs",
                 ".go", ".rs", ".php", ".sql", ".sh", ".ps1"}
MAX_FILES = 2000
MAX_FILE_BYTES = 512 * 1024


def _is_secret(relative_path: Path) -> bool:
    """Use the same credential-path policy as workspace read/write tools."""
    return _is_sensitive_relative_path(relative_path.as_posix())


def _language(path: Path) -> str:
    return {".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript/React",
            ".ts": "TypeScript", ".tsx": "TypeScript/React", ".html": "HTML",
            ".css": "CSS", ".json": "JSON", ".java": "Java", ".kt": "Kotlin",
            ".cs": "C#", ".go": "Go", ".rs": "Rust", ".php": "PHP",
            ".sql": "SQL", ".md": "Markdown"}.get(path.suffix.lower(), "Other")


class ProjectIndexer:
    def __init__(self, workspace: str | Path):
        self.root = Path(workspace).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise ToolError("Workspace must be an existing directory")

    def build(self) -> dict[str, Any]:
        files: list[dict[str, Any]] = []
        counts: dict[str, int] = {}
        total_bytes = 0
        skipped = {"secret": 0, "large": 0, "binary_or_unsupported": 0, "symlink": 0}
        for path in self.root.rglob("*"):
            try:
                rel = path.relative_to(self.root)
            except ValueError:
                continue
            if any(part in SKIP_DIRS for part in rel.parts):
                continue
            if path.is_symlink():
                skipped["symlink"] += 1
                continue
            if not path.is_file():
                continue
            if _is_secret(rel):
                skipped["secret"] += 1
                continue
            if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in {
                "Dockerfile", "Makefile", "requirements.txt", "Pipfile", "Procfile"}:
                skipped["binary_or_unsupported"] += 1
                continue
            try:
                size = path.stat().st_size
                if size > MAX_FILE_BYTES:
                    skipped["large"] += 1
                    continue
                raw = path.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw:
                skipped["binary_or_unsupported"] += 1
                continue
            digest = hashlib.sha256(raw).hexdigest()
            row: dict[str, Any] = {"path": rel.as_posix(), "size": size,
                                   "sha256": digest, "language": _language(path)}
            if path.suffix.lower() == ".py":
                try:
                    tree = ast.parse(raw.decode("utf-8", "replace"))
                    row["symbols"] = [
                        {"kind": "class" if isinstance(node, ast.ClassDef) else "function",
                         "name": node.name, "line": node.lineno}
                        for node in ast.walk(tree)
                        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                    ][:100]
                except (SyntaxError, ValueError):
                    row["parse_error"] = True
            files.append(row)
            counts[row["language"]] = counts.get(row["language"], 0) + 1
            total_bytes += size
            if len(files) >= MAX_FILES:
                break
        files.sort(key=lambda item: item["path"].casefold())
        manifest_hints = []
        for name, label in (("pyproject.toml", "Python project"), ("requirements.txt", "Python dependencies"),
                            ("package.json", "Node.js project"), ("Cargo.toml", "Rust project"),
                            ("go.mod", "Go project"), ("pom.xml", "Maven project"),
                            ("build.gradle", "Gradle project"), ("Dockerfile", "Container build")):
            if (self.root / name).is_file():
                manifest_hints.append(label)
        return {"generated_at": datetime.now(timezone.utc).isoformat(),
                "root_name": self.root.name, "file_count": len(files), "total_bytes": total_bytes,
                "language_counts": counts, "project_hints": manifest_hints,
                "skipped": skipped, "truncated": len(files) >= MAX_FILES,
                "files": files, "source_contents_persisted": False}


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.in_title = False
        self.headings: list[str] = []
        self.links: list[str] = []
        self._heading_depth = 0
        self._heading_text = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag.lower() == "title": self.in_title = True
        if re.fullmatch(r"h[1-3]", tag.lower()):
            self._heading_depth += 1
            self._heading_text = ""
        if tag.lower() == "a" and attrs.get("href") and len(self.links) < 40:
            href = attrs["href"].strip()
            if href and not href.lower().startswith(("javascript:", "data:")):
                self.links.append(href[:500])

    def handle_endtag(self, tag):
        if tag.lower() == "title": self.in_title = False
        if re.fullmatch(r"h[1-3]", tag.lower()) and self._heading_depth:
            self._heading_depth -= 1
            value = " ".join(self._heading_text.split())
            if value and len(self.headings) < 30: self.headings.append(value[:300])

    def handle_data(self, data):
        if self.in_title: self.title += data
        if self._heading_depth: self._heading_text += data


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LocalPreviewInspector:
    """Fetch one explicitly supplied loopback preview URL; no external navigation."""
    def inspect(self, url: str, timeout: float = 4.0) -> dict[str, Any]:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ToolError("Preview URL must use HTTP(S) and include a loopback host")
        if parsed.username or parsed.password:
            raise ToolError("Credentials in preview URLs are not permitted")
        host = parsed.hostname.lower()
        is_loopback = host == "localhost"
        if not is_loopback:
            try:
                is_loopback = ipaddress.ip_address(host).is_loopback
            except ValueError:
                is_loopback = False
        if not is_loopback:
            raise ToolError("Only localhost or an IP loopback address can be inspected")
        try:
            port = parsed.port
        except ValueError:
            raise ToolError("Preview URL contains an invalid port") from None
        if port is None or not 1 <= port <= 65535:
            raise ToolError("Specify a valid local preview port explicitly")
        if parsed.fragment:
            url = urllib.parse.urlunsplit(parsed._replace(fragment=""))
        request = urllib.request.Request(url, headers={"User-Agent": "Odysseus-APEX-LocalPreview/1.0",
                                                       "Accept": "text/html,application/xhtml+xml"}, method="GET")
        # Ignore proxy environment variables: a loopback URL must remain a
        # direct loopback connection and must not be forwarded to a proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(request, timeout=max(1.0, min(float(timeout), 6.0))) as response:
                status = response.status
                content_type = response.headers.get("Content-Type", "")
                body = response.read(512 * 1024 + 1)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                return {"ok": False, "url": url, "status": exc.code,
                        "error": "Redirects are not followed by the local preview inspector"}
            return {"ok": False, "url": url, "status": exc.code, "error": "Local preview returned an HTTP error"}
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return {"ok": False, "url": url, "status": None,
                    "error": f"Local preview could not be reached: {type(exc).__name__}"}
        if len(body) > 512 * 1024:
            return {"ok": False, "url": url, "status": status, "error": "Preview response exceeded 512 KiB"}
        if "html" not in content_type.lower():
            return {"ok": True, "url": url, "status": status, "content_type": content_type,
                    "title": "", "headings": [], "links": [], "note": "Response is not HTML; no DOM summary produced"}
        parser = _PageParser()
        parser.feed(body.decode("utf-8", "replace"))
        return {"ok": 200 <= status < 400, "url": url, "status": status,
                "content_type": content_type, "title": " ".join(parser.title.split())[:300],
                "headings": parser.headings, "links": parser.links,
                "bytes_read": len(body), "browser_automation": False,
                "note": "HTTP/HTML preview inspection only; JavaScript rendering and screenshots are not performed"}
