"""Managed localhost development server tool (`manage_localhost`).

Starts, health-checks, lists, inspects logs of, and stops local development
servers confined to the active workspace (or agent workdir), binding strictly
to 127.0.0.1 and verifying real process liveness, listening port, and HTTP
response before reporting a localhost URL.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

_MANAGED_SERVERS: Dict[str, Dict[str, Any]] = {}
_SERVERS_LOCK = threading.RLock()
_MAX_LOG_BYTES = 32_768
_BLOCKED_COMMAND_TOKENS = frozenset({"rm", "del", "rmdir", "format", "shutdown", "reboot", "curl", "wget"})


def _find_free_port(preferred: Optional[int] = None) -> int:
    if preferred is not None and 1024 <= preferred <= 65535:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            if sock.connect_ex(("127.0.0.1", preferred)) != 0:
                return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _http_probe(url: str, timeout: float = 2.0) -> Dict[str, Any]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            body = resp.read(65_536).decode("utf-8", errors="replace")
            title_match = re.search(r"<title[^>]*>(.*?)</title>", body, re.IGNORECASE | re.DOTALL)
            title = re.sub(r"\s+", " ", title_match.group(1)).strip()[:160] if title_match else ""
            return {"ok": True, "status": resp.status, "title": title}
    except urllib.error.HTTPError as exc:
        return {"ok": exc.code < 500, "status": exc.code, "title": "", "error": f"HTTP {exc.code}"}
    except Exception as exc:
        return {"ok": False, "status": None, "title": "", "error": str(exc)[:240]}


def _python_for_cwd(cwd: Path) -> str:
    for rel in ("venv/Scripts/python.exe", ".venv/Scripts/python.exe", "venv/bin/python", ".venv/bin/python"):
        candidate = cwd / rel
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _detect_server_command(cwd: Path, port: int, explicit_command: Optional[str]) -> List[str]:
    py = _python_for_cwd(cwd)
    if explicit_command:
        parts = shlex.split(explicit_command, posix=(os.name != "nt"))
        if not parts:
            raise ValueError("Empty command")
        if any(tok in {"&&", "||", ";", "|", ">", ">>", "<"} for tok in parts):
            raise ValueError("Shell chaining/redirection operators are not permitted in manage_localhost")
        if Path(parts[0]).name.lower() in _BLOCKED_COMMAND_TOKENS:
            raise ValueError(f"Command '{parts[0]}' is not permitted for localhost server startup")
        out: List[str] = []
        for idx, part in enumerate(parts):
            p = part.replace("{port}", str(port))
            if idx == 0 and p.lower() in {"python", "python3", "py"}:
                p = py
            out.append(p)
        return out

    for name in ("app.py", "main.py", "server.py"):
        target = cwd / name
        if target.is_file():
            text = target.read_text(encoding="utf-8", errors="replace")[:16_000]
            mod = target.stem
            if "FastAPI(" in text or "uvicorn" in text:
                return [py, "-m", "uvicorn", f"{mod}:app", "--host", "127.0.0.1", "--port", str(port)]
            return [py, str(target)]

    pkg = cwd / "package.json"
    if pkg.is_file():
        return ["npm", "run", "start", "--", "--port", str(port)]

    if (cwd / "index.html").is_file() or (cwd / "static" / "index.html").is_file():
        serve_dir = cwd if (cwd / "index.html").is_file() else cwd / "static"
        return [py, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", str(serve_dir)]

    raise ValueError(f"Could not detect a web server entry point in '{cwd}'. Provide an explicit command or create app.py/index.html.")


def _read_log_tail(log_path: Path) -> str:
    try:
        data = log_path.read_bytes()
        if len(data) > _MAX_LOG_BYTES:
            data = data[-_MAX_LOG_BYTES:]
        return data.decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


def _terminate_process(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=2)
        except Exception:
            pass


def stop_all_for_session(session_id: str) -> int:
    stopped = 0
    with _SERVERS_LOCK:
        for sid, rec in list(_MANAGED_SERVERS.items()):
            if rec.get("session_id") == session_id:
                _terminate_process(rec["proc"])
                rec["stopped"] = True
                stopped += 1
    return stopped


class ManageLocalhostTool:
    """Start, inspect, health-check, and stop managed localhost servers."""

    async def execute(self, content: str, ctx: dict) -> dict:
        from src.tool_execution import _resolve_search_root

        raw = (content or "").strip()
        try:
            args = json.loads(raw) if raw.startswith("{") else {}
        except (ValueError, TypeError):
            args = {}
        if not isinstance(args, dict):
            args = {}

        action = str(args.get("action") or "start").strip().lower()
        session_id = str(ctx.get("session_id") or "default")

        if action == "list":
            with _SERVERS_LOCK:
                rows = []
                for sid, rec in _MANAGED_SERVERS.items():
                    if rec.get("session_id") != session_id:
                        continue
                    alive = rec["proc"].poll() is None
                    rows.append({
                        "server_id": sid,
                        "pid": rec["pid"],
                        "port": rec["port"],
                        "url": rec["url"],
                        "cwd": rec["cwd"],
                        "alive": alive,
                        "command": rec["command"],
                    })
            return {"output": json.dumps({"servers": rows}, indent=2), "servers": rows, "exit_code": 0}

        if action in {"status", "health", "logs", "stop"}:
            server_id = str(args.get("server_id") or args.get("id") or "").strip()
            if not server_id:
                return {"error": f"manage_localhost: '{action}' requires server_id", "exit_code": 1}
            with _SERVERS_LOCK:
                rec = _MANAGED_SERVERS.get(server_id)
                if rec is None or rec.get("session_id") != session_id:
                    return {"error": f"manage_localhost: server '{server_id}' not found in this session", "exit_code": 1}

            if action == "stop":
                _terminate_process(rec["proc"])
                rec["stopped"] = True
                return {"output": f"Stopped localhost server {server_id} (PID {rec['pid']}, {rec['url']})", "exit_code": 0}

            alive = rec["proc"].poll() is None
            tail = _read_log_tail(Path(rec["log_path"]))
            probe = _http_probe(rec["url"]) if alive and _port_open(rec["port"]) else {"ok": False, "error": "Process exited" if not alive else "Port not listening"}
            payload = {
                "server_id": server_id,
                "pid": rec["pid"],
                "port": rec["port"],
                "url": rec["url"],
                "alive": alive,
                "port_listening": _port_open(rec["port"]) if alive else False,
                "health": probe,
                "log_tail": tail[-4000:],
            }
            return {"output": json.dumps(payload, indent=2), **payload, "exit_code": 0 if alive and probe.get("ok") else 1}

        if action != "start":
            return {"error": f"manage_localhost: unknown action '{action}'. Use start, status, list, logs, or stop.", "exit_code": 1}

        raw_cwd = str(args.get("cwd") or args.get("path") or ".").strip()
        try:
            cwd_str = _resolve_search_root(raw_cwd)
        except ValueError as exc:
            return {"error": f"manage_localhost: {exc}", "exit_code": 1}
        cwd = Path(cwd_str)
        if not cwd.is_dir():
            return {"error": f"manage_localhost: directory does not exist: {cwd}", "exit_code": 1}

        req_port = args.get("port")
        try:
            pref_port = int(req_port) if req_port is not None else None
        except (TypeError, ValueError):
            return {"error": "manage_localhost: invalid port", "exit_code": 1}
        port = _find_free_port(pref_port)
        explicit_cmd = args.get("command")
        try:
            argv = _detect_server_command(cwd, port, str(explicit_cmd) if explicit_cmd else None)
        except ValueError as exc:
            return {"error": f"manage_localhost: {exc}", "exit_code": 1}

        health_path = str(args.get("health_path") or "/").strip()
        if not health_path.startswith("/"):
            health_path = "/" + health_path
        startup_timeout = min(max(float(args.get("timeout") or 12.0), 2.0), 30.0)

        server_id = "srv_" + uuid.uuid4().hex[:10]
        log_dir = cwd / ".odysseus-logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{server_id}.log"

        env = dict(ctx.get("subproc_env") or os.environ)
        env["PORT"] = str(port)
        env["HOST"] = "127.0.0.1"
        env["PYTHONUNBUFFERED"] = "1"

        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
        log_handle = open(log_path, "wb")
        try:
            proc = subprocess.Popen(
                argv,
                cwd=str(cwd),
                env=env,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                creationflags=creationflags,
                start_new_session=(os.name != "nt"),
            )
        except OSError as exc:
            log_handle.close()
            return {"error": f"manage_localhost: failed to start server: {exc}", "exit_code": 1}
        finally:
            log_handle.close()

        url = f"http://127.0.0.1:{port}"
        probe_url = f"{url}{health_path}"
        deadline = time.monotonic() + startup_timeout
        probe: Dict[str, Any] = {"ok": False, "error": "Timed out waiting for server"}
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                tail = _read_log_tail(log_path)
                return {
                    "error": f"manage_localhost: server exited with code {proc.returncode} before becoming ready",
                    "exit_code": proc.returncode or 1,
                    "log_tail": tail[-4000:],
                    "command": argv,
                }
            if _port_open(port):
                probe = await asyncio.to_thread(_http_probe, probe_url, 2.0)
                if probe.get("ok"):
                    break
            await asyncio.sleep(0.35)

        if proc.poll() is not None or not probe.get("ok"):
            tail = _read_log_tail(log_path)
            _terminate_process(proc)
            return {
                "error": f"manage_localhost: server failed health check at {probe_url}: {probe.get('error', 'not ready')}",
                "exit_code": 1,
                "log_tail": tail[-4000:],
                "command": argv,
            }

        with _SERVERS_LOCK:
            _MANAGED_SERVERS[server_id] = {
                "server_id": server_id,
                "session_id": session_id,
                "pid": proc.pid,
                "port": port,
                "url": url,
                "cwd": str(cwd),
                "command": argv,
                "log_path": str(log_path),
                "proc": proc,
                "stopped": False,
            }

        result = {
            "ok": True,
            "server_id": server_id,
            "pid": proc.pid,
            "port": port,
            "url": url,
            "health": probe,
            "cwd": str(cwd),
            "command": argv,
        }
        return {"output": json.dumps(result, indent=2), **result, "exit_code": 0}
