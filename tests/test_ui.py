import asyncio
import tempfile
import unittest
from pathlib import Path
from textual.widgets import DataTable, Input, Tabs
from termscope.ui import TermScope, Confirm, Form

class UITests(unittest.IsolatedAsyncioTestCase):
    async def test_navigation_filter_and_dialogs(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=TermScope(tmp,interval=10,docker=False)
            async with app.run_test(size=(120,40)) as pilot:
                await pilot.pause(1)
                self.assertEqual(app.active,"processes")
                await pilot.press("o"); await pilot.pause()
                self.assertEqual(app.sort_index["processes"], 1)
                await pilot.press("3"); await pilot.pause()
                self.assertEqual(app.active,"worktrees")
                await pilot.press("g"); await pilot.pause()
                self.assertIsInstance(app.screen,Form)
                await pilot.press("escape"); await pilot.pause()
                await pilot.press("2","slash"); await pilot.pause()
                self.assertTrue(app.query_one("#filter",Input).display)
                await pilot.press("p","y","enter","escape"); await pilot.pause()
                self.assertEqual(app.filter_text,"")
                app.push_screen(Confirm("Test","Confirm test?")); await pilot.pause()
                self.assertIsInstance(app.screen,Confirm)
                await pilot.press("n"); await pilot.pause()
                await pilot.press("question_mark"); await pilot.pause()
                from termscope.ui import Viewer
                self.assertIsInstance(app.screen,Viewer)
                await pilot.press("escape"); await pilot.pause()
