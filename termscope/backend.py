"""Read-only snapshots and explicitly requested local operations. No shell execution."""
from __future__ import annotations
import asyncio
import getpass
import os
import re
import shutil
import subprocess
import json
from dataclasses import asdict
from dataclasses import dataclass
from pathlib import Path
import psutil

class MonitorError(Exception):
    pass

async def command(*args: str, timeout: float = 8) -> str:
    if not args or not shutil.which(args[0]):
        raise MonitorError(f"{args[0] if args else 'Command'} is not installed or on PATH")
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE, **options)
    except OSError as exc:
        raise MonitorError(str(exc)) from exc
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError as exc:
        proc.kill(); await proc.communicate()
        raise MonitorError(f"{args[0]} timed out after {timeout:g}s") from exc
    except asyncio.CancelledError:
        proc.kill(); await proc.communicate(); raise
    if proc.returncode:
        raise MonitorError((stderr.decode("utf-8", "replace").strip() or f"{args[0]} exited {proc.returncode}")[:3000])
    return stdout.decode("utf-8", "replace")

@dataclass(frozen=True)
class Container:
    id: str
    name: str
    image: str
    state: str
    status: str
    ports: str

@dataclass(frozen=True)
class Process:
    pid: int
    name: str
    cpu: float
    memory: int
    user: str
    status: str
    started: float

@dataclass(frozen=True)
class Worktree:
    path: str
    head: str
    branch: str
    locked: bool
    prunable: bool
    dirty: bool | None = None

def parse_worktrees(raw: str) -> list[Worktree]:
    result = []
    for block in raw.split("\0\0"):
        fields = {}
        for line in block.strip("\0").split("\0"):
            key, _, value = line.partition(" ")
            fields[key] = value
        if "worktree" not in fields: continue
        branch = fields.get("branch", "").removeprefix("refs/heads/") or ("detached" if "detached" in fields else "bare")
        result.append(Worktree(fields["worktree"], fields.get("HEAD", ""), branch,
                               "locked" in fields, "prunable" in fields))
    return result

async def containers() -> list[Container]:
    raw = await command("docker", "ps", "-a", "--no-trunc", "--format", "{{json .}}", timeout=5)
    try:
        return [Container(d["ID"], d.get("Names", ""), d.get("Image", ""), d.get("State", ""),
                          d.get("Status", ""), d.get("Ports", "")) for d in map(json.loads, raw.splitlines()) if d]
    except (ValueError, KeyError) as exc: raise MonitorError("Unexpected Docker output") from exc

def export_snapshot(path: str, view: str, rows: list) -> None:
    """Write a local JSON snapshot without overwriting an existing file."""
    from datetime import datetime, timezone
    destination = Path(path).expanduser().absolute()
    payload = {"view": view, "captured_at": datetime.now(timezone.utc).isoformat(),
               "rows": [asdict(row) for row in rows]}
    try:
        with destination.open("x", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
    except OSError as exc:
        raise MonitorError(f"Could not write snapshot: {exc}") from exc

def process_snapshot() -> tuple[list[Process], float, float, int]:
    rows = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info", "username", "status", "create_time"], ad_value=None):
        try:
            i = p.info; mem = i["memory_info"]
            rows.append(Process(i["pid"], i["name"] or "?", i["cpu_percent"] or 0.0,
                                mem.rss if mem else 0, i["username"] or "", i["status"] or "?", i["create_time"] or 0))
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess): continue
    rows.sort(key=lambda p: (-p.cpu, -p.memory, p.pid))
    return rows, psutil.cpu_percent(), psutil.virtual_memory().percent, len(rows)

async def worktrees(repo: str) -> list[Worktree]:
    raw = await command("git", "-C", repo, "worktree", "list", "--porcelain", "-z")
    trees = parse_worktrees(raw)
    sem = asyncio.Semaphore(6)
    async def check(t: Worktree) -> Worktree:
        if t.prunable: return t
        try:
            async with sem:
                status = await command("git", "-C", t.path, "status", "--porcelain", "--untracked-files=normal", timeout=4)
            return Worktree(t.path, t.head, t.branch, t.locked, t.prunable, bool(status.strip()))
        except MonitorError: return t
    return list(await asyncio.gather(*(check(t) for t in trees)))

async def docker_action(action: str, ident: str) -> str:
    if action not in {"start", "stop", "restart", "logs"} or not re.fullmatch(r"[a-f0-9]{12,64}", ident):
        raise MonitorError("Invalid container action or ID")
    if action == "logs":
        # Docker writes container stderr to its own stderr. Capture both streams for logs.
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        if not shutil.which("docker"): raise MonitorError("Docker is not on PATH")
        proc = await asyncio.create_subprocess_exec("docker", "logs", "--tail", "150", ident,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **options)
        try: out, _ = await asyncio.wait_for(proc.communicate(), 10)
        except asyncio.TimeoutError as exc:
            proc.kill(); await proc.communicate(); raise MonitorError("Docker logs timed out") from exc
        if proc.returncode: raise MonitorError(out.decode("utf-8", "replace")[:3000])
        return out.decode("utf-8", "replace")[-100000:]
    return await command("docker", action, ident, timeout=45)

def terminate_process(pid: int, started: float) -> None:
    """Terminate only an unchanged process owned by the current user."""
    try:
        me = psutil.Process(); p = psutil.Process(pid)
        protected = {0, 1, me.pid, *(a.pid for a in me.parents())}
        if pid in protected or p.create_time() != started: raise MonitorError("Protected or changed process")
        if p.username().casefold() != me.username().casefold(): raise MonitorError("Only your own processes can be terminated")
        p.terminate()
    except (psutil.Error, OSError) as exc: raise MonitorError(str(exc)) from exc

async def remove_worktree(repo: str, tree: Worktree) -> str:
    current = await worktrees(repo)
    match = next((t for t in current if t.path == tree.path), None)
    if not match or match == current[0] or match.locked or match.prunable or match.dirty is not False:
        raise MonitorError("Only clean, unlocked, non-primary worktrees can be removed")
    return await command("git", "-C", repo, "worktree", "remove", "--", tree.path)

async def add_worktree(repo: str, path: str, branch: str = "") -> str:
    target = Path(path).expanduser().absolute()
    if target.exists(): raise MonitorError("Destination already exists")
    if not target.parent.is_dir(): raise MonitorError("Destination parent does not exist")
    if branch:
        if branch.startswith("-"): raise MonitorError("Invalid branch name")
        await command("git", "-C", repo, "check-ref-format", "--branch", branch)
        return await command("git", "-C", repo, "worktree", "add", "-b", branch, "--", str(target), "HEAD", timeout=45)
    return await command("git", "-C", repo, "worktree", "add", "--detach", "--", str(target), "HEAD", timeout=45)
