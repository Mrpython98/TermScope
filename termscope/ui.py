from __future__ import annotations
import asyncio
import re
import time
from pathlib import Path
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Input, Static, Tab, Tabs, TextArea
from . import backend as b

def safe(value) -> str:
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(value))

def size(n: int) -> str:
    return f"{n / 1024**2:,.1f} MiB"

class Confirm(ModalScreen[bool]):
    BINDINGS = [("escape", "cancel", "Cancel"), ("y", "yes", "Confirm"), ("n", "cancel", "Cancel")]
    def __init__(self, title: str, message: str):
        super().__init__(); self.title_text, self.message = title, message
    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-box"):
            yield Static(self.title_text, classes="modal-title", markup=False)
            yield Static(self.message, classes="modal-message", markup=False)
            with Horizontal(classes="modal-actions"):
                yield Button("Cancel", id="cancel")
                yield Button("Confirm", variant="error", id="confirm")
    def on_button_pressed(self, event: Button.Pressed): self.dismiss(event.button.id == "confirm")
    def action_cancel(self): self.dismiss(False)
    def action_yes(self): self.dismiss(True)

class Form(ModalScreen[tuple[str, str] | None]):
    BINDINGS = [("escape", "cancel", "Cancel")]
    def __init__(self, mode: str, initial: str = ""):
        super().__init__(); self.mode, self.initial = mode, initial
    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-box"):
            titles = {"repo": "Select Git repository", "new": "Create worktree", "export": "Export snapshot"}
            labels = {"repo": "Repository directory", "new": "New worktree directory",
                      "export": "New JSON file path (existing files are never overwritten)"}
            yield Static(titles[self.mode], classes="modal-title")
            yield Static(labels[self.mode], classes="modal-message")
            yield Input(value=self.initial, placeholder="Absolute or relative path", id="path")
            if self.mode == "new":
                yield Static("New branch name (leave blank for detached HEAD)", classes="modal-message")
                yield Input(placeholder="feature/my-work", id="branch")
            with Horizontal(classes="modal-actions"):
                yield Button("Cancel", id="cancel")
                yield Button("Apply", variant="primary", id="apply")
    def on_mount(self): self.query_one("#path", Input).focus()
    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "cancel": self.dismiss(None)
        else: self.submit()
    def on_input_submitted(self, event: Input.Submitted): self.submit()
    def submit(self):
        path = self.query_one("#path", Input).value.strip()
        if not path: self.query_one("#path", Input).focus(); return
        branch = self.query_one("#branch", Input).value.strip() if self.mode == "new" else ""
        self.dismiss((path, branch))
    def action_cancel(self): self.dismiss(None)

class Viewer(ModalScreen[None]):
    BINDINGS = [("escape", "close", "Close"), ("q", "close", "Close")]
    def __init__(self, title: str, content: str):
        super().__init__(); self.title_text, self.content = title, content
    def compose(self) -> ComposeResult:
        with Vertical(classes="viewer-box"):
            yield Static(self.title_text, classes="modal-title", markup=False)
            yield TextArea(safe(self.content) if "\n" not in self.content else "\n".join(safe(x) for x in self.content.splitlines()), read_only=True)
            yield Static("Esc / Q to close", classes="modal-message")
    def action_close(self): self.dismiss(None)

class TermScope(App):
    CSS_PATH = "theme.tcss"
    TITLE = "TermScope"
    BINDINGS = [
        Binding("1", "tab('containers')", "Containers"), Binding("2", "tab('processes')", "Processes"),
        Binding("3", "tab('worktrees')", "Worktrees"), Binding("slash", "filter", "Filter"),
        Binding("s", "start", "Start"), Binding("d", "stop", "Stop / remove"),
        Binding("r", "restart", "Restart"), Binding("l", "logs", "Logs / info"),
        Binding("n", "new", "New tree"), Binding("g", "repo", "Repo"),
        Binding("o", "sort", "Sort"), Binding("e", "export", "Export"),
        Binding("f5", "refresh", "Refresh"), Binding("escape", "clear_filter", "Clear filter", show=False),
        Binding("question_mark", "help", "Help"),
        Binding("q", "quit", "Quit"),
    ]
    def __init__(self, repo: str, interval: float = 2, docker: bool = True):
        super().__init__(); self.repo = str(Path(repo).expanduser().absolute())
        self.interval, self.docker = interval, docker
        self.active = "containers" if docker else "processes"
        self.rows = {"containers": [], "processes": [], "worktrees": []}
        self.errors = {}; self.filter_text = ""; self.selected = None
        self._refreshing = False; self._last_git = 0.0; self._busy = False
        self._keys = {}; self._last_display = None
        self.sort_index = {"containers": 0, "processes": 0, "worktrees": 0}

    def compose(self) -> ComposeResult:
        with Horizontal(id="masthead"):
            yield Static("◈  TERMSCOPE\n   LOCAL SYSTEM MONITOR", id="brand")
            yield Static("Collecting system metrics…", id="metrics", markup=False)
        yield Tabs(Tab("01  Containers", id="containers"), Tab("02  Processes", id="processes"),
                   Tab("03  Worktrees", id="worktrees"), id="tabs")
        yield Input(placeholder="Filter current view · Enter to keep · Esc to clear", id="filter")
        yield DataTable(id="table", cursor_type="row", zebra_stripes=True)
        yield Static("Select a row for details.", id="details", markup=False)
        yield Static("Ready", id="status", markup=False)
        yield Footer()

    def on_mount(self):
        self.query_one("#filter", Input).display = False
        self.query_one("#tabs", Tabs).active = self.active
        self.configure_table()
        self.set_interval(self.interval, self.schedule_refresh)
        self.schedule_refresh()

    def schedule_refresh(self):
        if not self._refreshing: self.run_worker(self.refresh_data(), group="refresh", exit_on_error=False)

    async def refresh_data(self, force_git: bool = False):
        if self._refreshing: return
        self._refreshing = True
        repo_at_start = self.repo
        try:
            jobs = {"processes": asyncio.to_thread(b.process_snapshot)}
            if self.docker: jobs["containers"] = b.containers()
            if force_git or time.monotonic() - self._last_git > max(10, self.interval):
                jobs["worktrees"] = b.worktrees(repo_at_start); self._last_git = time.monotonic()
            results = await asyncio.gather(*jobs.values(), return_exceptions=True)
            for kind, result in zip(jobs, results):
                if kind == "worktrees" and repo_at_start != self.repo:
                    self._last_git = 0
                    continue
                if isinstance(result, BaseException):
                    self.errors[kind] = safe(result); self.rows[kind] = []
                else:
                    self.errors.pop(kind, None)
                    if kind == "processes":
                        result, cpu, mem, count = result
                        self.query_one("#metrics", Static).update(f"CPU  {cpu:5.1f}%     RAM  {mem:5.1f}%     PROCESSES  {count}")
                    self.rows[kind] = result
            self.draw_table()
        except Exception as exc:
            self.query_one("#status", Static).update("Refresh failed: " + safe(exc))
        finally:
            self._refreshing = False
            if repo_at_start != self.repo: self.schedule_refresh()

    def configure_table(self):
        t = self.query_one("#table", DataTable); t.clear(columns=True)
        cols = {"containers": ("Name", "Image", "State", "Ports"),
                "processes": ("PID", "Process", "CPU %", "Memory", "User", "State"),
                "worktrees": ("Branch", "Path", "HEAD", "Changes")}[self.active]
        t.add_columns(*cols); self._last_display = None; self.selected = None; self._keys = {}
        self.draw_table()

    def row_key(self, r):
        return str(r.id if self.active == "containers" else r.pid if self.active == "processes" else r.path)

    def cells(self, r):
        if self.active == "containers": return (r.name, r.image, r.state, r.ports or "—")
        if self.active == "processes": return (r.pid, r.name, f"{r.cpu:.1f}", size(r.memory), r.user, r.status)
        return (r.branch, r.path, r.head[:10], "unknown" if r.dirty is None else "modified" if r.dirty else "clean")

    def sort_modes(self):
        return {
            "containers": [("Name", lambda r: r.name.casefold()), ("State", lambda r: (r.state, r.name.casefold())), ("Image", lambda r: r.image.casefold())],
            "processes": [("CPU", lambda r: (-r.cpu, r.pid)), ("Memory", lambda r: (-r.memory, r.pid)), ("Name", lambda r: (r.name.casefold(), r.pid)), ("PID", lambda r: r.pid)],
            "worktrees": [("Branch", lambda r: r.branch.casefold()), ("Path", lambda r: r.path.casefold()), ("Changes", lambda r: (r.dirty is None, not bool(r.dirty), r.path))],
        }[self.active]

    def visible_rows(self):
        rows = [r for r in self.rows[self.active] if self.filter_text.casefold() in " ".join(map(str, self.cells(r))).casefold()]
        return sorted(rows, key=self.sort_modes()[self.sort_index[self.active]][1])

    def action_sort(self):
        self.sort_index[self.active] = (self.sort_index[self.active] + 1) % len(self.sort_modes())
        self.draw_table()
        self.notify("Sorted by " + self.sort_modes()[self.sort_index[self.active]][0])

    def action_export(self):
        rows, view = self.visible_rows(), self.active
        if not rows: self.notify("No rows to export", severity="warning"); return
        def chosen(result):
            if result:
                path = result[0]
                async def save():
                    await asyncio.to_thread(b.export_snapshot, path, view, rows)
                self.confirm("Export snapshot?", f"Write {len(rows)} {view} rows to {safe(path)}? This may include usernames or local paths.", save)
        self.push_screen(Form("export", f"termscope-{view}.json"), chosen)

    def draw_table(self):
        t = self.query_one("#table", DataTable)
        visible = self.visible_rows()
        signature = (self.active, tuple(visible), self.filter_text, self.errors.get(self.active), self.repo, self.sort_index[self.active])
        if signature == self._last_display: return
        previous = self.selected; t.clear(); self._keys = {}
        for r in visible:
            key = self.row_key(r); self._keys[key] = r
            t.add_row(*(Text(safe(c)) for c in self.cells(r)), key=key)
        self._last_display = signature
        keys = list(self._keys)
        if keys:
            key = previous if previous in self._keys else keys[0]
            t.move_cursor(row=keys.index(key)); self.selected = key
        else: self.selected = None
        self.update_details()
        error = self.errors.get(self.active)
        order = self.sort_modes()[self.sort_index[self.active]][0]
        self.query_one("#status", Static).update(safe(error) if error else f"{len(keys)} {self.active}  ·  {order}  ·  " + ("Repo: " + self.repo if self.active == "worktrees" else "Live local view"))

    def update_details(self):
        r = self._keys.get(self.selected)
        if not r: text = self.errors.get(self.active, "No matching rows. Press / to filter or F5 to refresh.")
        elif self.active == "containers": text = f"CONTAINER  {r.name}\nImage  {r.image}    State  {r.status}\nID  {r.id}\nS start   D stop   R restart   L logs"
        elif self.active == "processes": text = f"PROCESS  {r.name}  ·  PID {r.pid}\nUser  {r.user or 'unknown'}    Memory  {size(r.memory)}    CPU  {r.cpu:.1f}%\nD terminate your own process   L details"
        else: text = f"WORKTREE  {r.branch}\n{r.path}\nHEAD  {r.head}    Locked  {'yes' if r.locked else 'no'}\nN new   D remove clean tree   G change repository"
        self.query_one("#details", Static).update(safe(text) if "\n" not in text else "\n".join(safe(x) for x in text.splitlines()))

    def on_tabs_tab_activated(self, event: Tabs.TabActivated):
        if event.tab.id in self.rows and event.tab.id != self.active:
            self.active = event.tab.id; self.filter_text = ""
            field = self.query_one("#filter", Input); field.value = ""; field.display = False
            self.configure_table()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted):
        key = event.row_key.value
        if key in self._keys: self.selected = key; self.update_details()

    def on_data_table_row_selected(self, event: DataTable.RowSelected):
        self.selected = event.row_key.value; self.action_logs()

    def action_tab(self, name: str):
        self.query_one("#tabs", Tabs).active = name
        self.query_one("#table", DataTable).focus()

    def action_filter(self):
        field = self.query_one("#filter", Input); field.display = True; field.focus()

    def on_input_changed(self, event: Input.Changed):
        if event.input.id == "filter": self.filter_text = event.value; self.draw_table()

    def on_input_submitted(self, event: Input.Submitted):
        if event.input.id == "filter": self.query_one("#table", DataTable).focus()

    def action_clear_filter(self):
        field = self.query_one("#filter", Input); field.value = ""; field.display = False
        self.filter_text = ""; self.draw_table(); self.query_one("#table", DataTable).focus()

    def action_refresh(self):
        self._last_git = 0; self.schedule_refresh()

    def action_help(self):
        self.push_screen(Viewer("TermScope · Keyboard guide", "1 / 2 / 3   Containers / Processes / Worktrees\n"
            "Arrows      Select a row\n/           Filter; Enter keeps the filter, Esc clears it\n"
            "S / D / R   Start / stop / restart container\nD           Terminate owned process or remove clean worktree\n"
            "L / Enter   Logs or details\nN           Create worktree\nG           Select repository\n"
            "O           Cycle sort order\nE           Export visible rows to a new JSON file\n"
            "F5          Refresh\nQ           Quit\n?           Show this guide"))

    def selected_row(self):
        r = self._keys.get(self.selected)
        if not r: self.notify("Select a row first", severity="warning")
        return r

    def confirm(self, title, message, operation):
        if self._busy: self.notify("An operation is already running", severity="warning"); return
        def result(ok):
            if ok: self.run_worker(self.perform(operation), group="operation", exit_on_error=False)
        self.push_screen(Confirm(title, message), result)

    async def perform(self, operation):
        self._busy = True
        try:
            await operation(); self.notify("Operation completed")
        except Exception as exc: self.notify(safe(exc), severity="error", timeout=8)
        finally:
            self._busy = False; self._last_git = 0
            await self.refresh_data(force_git=True)

    def action_start(self):
        r = self.selected_row()
        if self.active == "containers" and r:
            self.confirm("Start container?", f"Start {safe(r.name)}?", lambda: b.docker_action("start", r.id))

    def action_stop(self):
        r = self.selected_row()
        if not r: return
        if self.active == "containers": self.confirm("Stop container?", f"Stop {safe(r.name)}?", lambda: b.docker_action("stop", r.id))
        elif self.active == "processes":
            async def stop(): await asyncio.to_thread(b.terminate_process, r.pid, r.started)
            self.confirm("Terminate process?", f"Terminate {safe(r.name)} (PID {r.pid})? Unsaved work may be lost.", stop)
        else: self.confirm("Remove worktree?", f"Remove clean worktree at {safe(r.path)}?", lambda: b.remove_worktree(self.repo, r))

    def action_restart(self):
        r = self.selected_row()
        if self.active == "containers" and r:
            self.confirm("Restart container?", f"Restart {safe(r.name)}?", lambda: b.docker_action("restart", r.id))

    def action_logs(self):
        r = self.selected_row()
        if not r: return
        if self.active == "containers": self.run_worker(self.show_logs(r), group="logs", exit_on_error=False)
        elif self.active == "processes":
            import psutil
            try:
                p = psutil.Process(r.pid)
                with p.oneshot(): content = f"PID: {p.pid}\nName: {p.name()}\nExecutable: {p.exe()}\nCommand: {' '.join(p.cmdline())}\nWorking directory: {p.cwd()}"
            except psutil.Error as exc: content = str(exc)
            self.push_screen(Viewer("Process details", content))
        else: self.push_screen(Viewer("Worktree details", f"Path: {r.path}\nBranch: {r.branch}\nHEAD: {r.head}\nLocked: {r.locked}\nDirty: {r.dirty}"))

    async def show_logs(self, r):
        try:
            output = await b.docker_action("logs", r.id)
            self.push_screen(Viewer("Logs · " + safe(r.name), output or "No logs."))
        except Exception as exc: self.notify(safe(exc), severity="error")

    def action_repo(self):
        def chosen(result):
            if result:
                self.run_worker(self.set_repo(result[0]), group="repo", exit_on_error=False)
        self.push_screen(Form("repo", self.repo), chosen)

    async def set_repo(self, path):
        try:
            resolved = str(Path(path).expanduser().absolute())
            await b.command("git", "-C", resolved, "rev-parse", "--git-common-dir")
            self.repo = resolved; self._last_git = 0; await self.refresh_data(force_git=True)
            self.notify("Repository selected")
        except Exception as exc: self.notify(safe(exc), severity="error")

    def action_new(self):
        if self.active != "worktrees": self.notify("Switch to Worktrees with 3 first"); return
        def chosen(result):
            if result:
                path, branch = result
                self.confirm("Create worktree?", f"Create {safe(path)} from HEAD" + (f" on new branch {safe(branch)}?" if branch else " in detached mode?"),
                             lambda: b.add_worktree(self.repo, path, branch))
        self.push_screen(Form("new"), chosen)
