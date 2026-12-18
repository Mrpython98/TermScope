import asyncio
import os
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from pathlib import Path
from termscope import backend as b

def git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True, text=True)

class BackendTests(unittest.IsolatedAsyncioTestCase):
    def test_export_never_overwrites(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.json"
            row = b.Process(42, "example", 2.0, 1024, "local", "running", 1.0)
            b.export_snapshot(str(path), "processes", [row])
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["view"], "processes")
            self.assertEqual(data["rows"][0]["pid"], 42)
            with self.assertRaises(b.MonitorError):
                b.export_snapshot(str(path), "processes", [])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), data)

    def test_parse(self):
        rows = b.parse_worktrees("worktree /tmp/a b\0HEAD abc\0branch refs/heads/main\0\0worktree /tmp/c\0HEAD def\0detached\0locked reason\0\0")
        self.assertEqual(rows[0].branch, "main")
        self.assertEqual(rows[1].branch, "detached")
        self.assertTrue(rows[1].locked)

    async def test_worktree_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); repo=root/"repo"; repo.mkdir()
            git(repo,"init"); git(repo,"-c","user.name=Test","-c","user.email=test@example.test","commit","--allow-empty","-m","initial")
            target=root/"second tree"
            await b.add_worktree(str(repo),str(target),"test-branch")
            trees=await b.worktrees(str(repo)); self.assertEqual(len(trees),2)
            tree=next(t for t in trees if Path(t.path)==target)
            (target/"untracked.txt").write_text("test",encoding="utf-8")
            with self.assertRaises(b.MonitorError): await b.remove_worktree(str(repo),tree)
            (target/"untracked.txt").unlink()
            await b.remove_worktree(str(repo),tree)
            self.assertFalse(target.exists())
            with self.assertRaises(b.MonitorError): await b.remove_worktree(str(repo),trees[0])

    async def test_invalid_actions(self):
        with self.assertRaises(b.MonitorError): await b.docker_action("stop","--bad")
        import psutil
        with self.assertRaises(b.MonitorError): b.terminate_process(os.getpid(),psutil.Process().create_time())

    async def test_docker_parsing(self):
        payload='{"ID":"abcdef123456","Names":"web","Image":"nginx","State":"running","Status":"Up","Ports":"80/tcp"}\n'
        with patch.object(b,"command",new=AsyncMock(return_value=payload)):
            rows=await b.containers()
        self.assertEqual(rows[0].name,"web")
        self.assertEqual(rows[0].state,"running")
