from __future__ import annotations

import asyncio
import os
import re
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

class ToolError(RuntimeError):
    pass

@dataclass(frozen=True)
class ToolResult:
    execution_id: str
    tool: str
    ok: bool
    output: Any = None
    error: str | None = None
    exit_code: int | None = None

SENSITIVE_NAMES = {
    ".env", ".npmrc", ".pypirc", ".netrc", "id_rsa", "id_ed25519",
    "id_ecdsa", "id_dsa", "id_ed25519_sk", "id_ecdsa_sk", "credentials",
    "credentials.json", "auth.json", "token.json", "oauth.json",
    "service-account.json", "service_account.json", "secrets",
    "secrets.json", "secrets.yaml", "secrets.yml",
}
SENSITIVE_DIRS = {".git", ".ssh", ".aws", ".azure", ".gnupg", ".kube", ".docker", ".apex-backups"}
SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"}

def _is_sensitive_relative_path(relative: str) -> bool:
    parts = PurePosixPath(str(relative).replace("\\", "/")).parts
    for part in parts:
        lowered = part.lower()
        if (lowered in SENSITIVE_NAMES or lowered in SENSITIVE_DIRS
                or lowered.startswith(".env.")
                or Path(lowered).suffix in SENSITIVE_SUFFIXES
                or "credential" in lowered or "secret" in lowered):
            return True
    return False


class WorkspaceTools:
    """Small, auditable tool set confined to one explicitly authorized workspace."""

    def __init__(self, workspace: str | Path, command_timeout: int = 90):
        self.workspace = Path(workspace).expanduser().resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.command_timeout = max(1, min(int(command_timeout), 300))

    def _path(self, relative: str, *, allow_backup: bool = False) -> Path:
        if not isinstance(relative, str) or not relative.strip() or "\x00" in relative:
            raise ToolError("A non-empty valid relative path is required")
        windows_path = PureWindowsPath(relative)
        if Path(relative).is_absolute() or windows_path.is_absolute() or windows_path.drive:
            raise ToolError("Absolute paths are not allowed")
        normalized = relative.replace("\\", os.sep)
        parts = Path(normalized).parts
        is_managed_backup = bool(
            len(parts) == 2 and parts[0] == ".apex-backups" and (
                re.fullmatch(r"chg_[0-9a-f]{12}\.bak", parts[1])
                or re.fullmatch(r"mchg_[0-9a-f]{12}-\d+\.bak", parts[1])
            )
        )
        if _is_sensitive_relative_path(relative) and not (allow_backup and is_managed_backup):
            raise ToolError("Access to sensitive secret, configuration, backup, and credential paths is blocked")
        lexical = self.workspace / normalized
        cursor = self.workspace
        for part in parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise ToolError("Symbolic-link paths are not accepted")
        candidate = lexical.resolve()
        try:
            candidate.relative_to(self.workspace)
        except ValueError:
            raise ToolError("Path is outside the authorized workspace") from None
        if candidate == self.workspace:
            raise ToolError("A file path, not the workspace root, is required")
        return candidate

    def list_files(self, relative: str = ".", limit: int = 300) -> list[dict]:
        base = self.workspace if relative == "." else self._path(relative)
        if not base.exists() or not base.is_dir():
            raise ToolError("Directory does not exist")
        rows = []
        for item in sorted(base.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold())):
            if (item.name in {".git", "__pycache__", ".venv", "node_modules", ".apex-backups"}
                    or item.is_symlink() or _is_sensitive_relative_path(str(item.relative_to(self.workspace)))):
                continue
            rows.append({"name": item.name, "path": str(item.relative_to(self.workspace)),
                         "type": "directory" if item.is_dir() else "file",
                         "size": item.stat().st_size if item.is_file() else None})
            if len(rows) >= max(1, min(int(limit), 1000)):
                break
        return rows

    def read_file(self, relative: str, max_chars: int = 100_000) -> str:
        path = self._path(relative)
        if not path.is_file():
            raise ToolError("File does not exist")
        if path.stat().st_size > max_chars * 4:
            raise ToolError("File is too large; use a smaller file or increase the approved limit")
        return path.read_text(encoding="utf-8", errors="replace")[:max_chars]

    def write_file(self, relative: str, content: str) -> dict:
        path = self._path(relative)
        if not isinstance(content, str):
            raise ToolError("content must be text")
        path.parent.mkdir(parents=True, exist_ok=True)
        # Use an exclusive, unpredictable sibling temp file. A fixed suffix could
        # be pre-created as a symlink by another local process before write_text.
        temp = path.with_name(f".apex-{uuid.uuid4().hex}.tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        try:
            descriptor = os.open(temp, flags, 0o666)
        except FileExistsError:
            raise ToolError("A safe temporary write path collided; retry the operation") from None
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
        return {"path": str(path.relative_to(self.workspace)), "bytes": path.stat().st_size}

    def validate_command(self, argv: list[str]) -> str | None:
        """Validate a command without executing it; return a rejection reason."""
        if not isinstance(argv, list) or not argv or len(argv) > 40 or not all(isinstance(x, str) and x for x in argv):
            return "Command must be a non-empty argument array with at most 40 string arguments"
        executable = Path(argv[0]).name.lower()
        if executable.endswith(".exe"):
            executable = executable[:-4]
        allowed = {"python", "python3", "pytest", "node", "npm", "git"}
        if executable not in allowed:
            return f"Executable is not in the initial allowlist: {argv[0]}"
        if executable in {"python", "python3", "node"}:
            if len(argv) < 2 or argv[1].startswith("-"):
                return "Run a workspace script file; inline code and interpreter flags are disabled"
            try:
                self._path(argv[1])
            except ToolError as exc:
                return str(exc)
        if executable == "pytest":
            if len(argv) > 1 and not argv[1].startswith("-"):
                try:
                    self._path(argv[1])
                except ToolError as exc:
                    return str(exc)
        if executable == "git" and (len(argv) < 2 or argv[1] not in {"status", "diff", "log", "branch"}):
            return "Only read-only Git inspection commands are enabled"
        if executable == "npm" and (len(argv) < 2 or argv[1] not in {"install", "ci", "run", "test", "build", "start", "list"}):
            return "This npm command is not enabled by the initial policy"
        if any(x in {"&&", "||", "|", ">", "<", ";", "\\n", "\\r"} for x in argv):
            return "Shell operators and multiline arguments are not accepted"
        return None

    async def run_command(self, argv: list[str], timeout: int | None = None) -> ToolResult:
        execution_id = "exec_" + uuid.uuid4().hex[:12]
        rejection = self.validate_command(argv)
        if rejection:
            return ToolResult(execution_id, "run_command", False, error=rejection)
        limit = max(1, min(int(timeout or self.command_timeout), self.command_timeout))
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, cwd=str(self.workspace), stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=limit)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.communicate()
                return ToolResult(execution_id, "run_command", False,
                                  output={"stdout": "", "stderr": f"Timed out after {limit}s"},
                                  error="command_timeout", exit_code=-1)
            return ToolResult(execution_id, "run_command", proc.returncode == 0,
                              output={"stdout": stdout.decode("utf-8", "replace")[-30000:],
                                      "stderr": stderr.decode("utf-8", "replace")[-30000:]},
                              exit_code=proc.returncode,
                              error=None if proc.returncode == 0 else "command_failed")
        except FileNotFoundError:
            return ToolResult(execution_id, "run_command", False, error=f"Executable not installed: {argv[0]}")
        except OSError as exc:
            return ToolResult(execution_id, "run_command", False, error=f"{type(exc).__name__}: {exc}")
