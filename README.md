# TermScope

Keyboard-driven Python dashboard for local Docker containers, processes and Git worktrees.

## Run

Requires Python 3.11+, Git for worktrees, and the Docker CLI/daemon for containers.

On Windows, double-click **Start TermScope.bat**. The first launch creates a
virtual environment and installs dependencies, which requires internet access.

```sh
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -e .
termscope --repo /path/to/repository
```

You can also run `python -m termscope`. Use `--no-docker` to skip Docker or `--interval 3` to adjust polling. If a service is unavailable, its view shows the error and the other views remain usable.

## Keys

| Key | Action |
| --- | --- |
| `1` / `2` / `3` | Containers / processes / worktrees |
| Arrow keys | Select a row |
| `/` | Filter the active view; Enter keeps the filter, Esc clears it |
| `s` / `d` / `r` | Start / stop / restart a container |
| `d` on a process | Terminate an owned process after confirmation |
| `n` / `d` on worktrees | Create / remove a clean worktree |
| `g` | Select a Git repository |
| `l` or Enter | Container logs or row details |
| `F5` | Refresh |
| `o` | Cycle the sort order for the current view |
| `e` | Export the filtered view to a new local JSON file |
| `q` | Quit |
| `?` | Open the keyboard guide |

Disruptive actions require confirmation. Process termination is limited to processes owned by the current user and excludes the monitor and its ancestors. Worktree removal never uses force and rejects the primary, locked, dirty or unverified tree. Creating a tree without a branch uses detached HEAD. Providing a branch creates a new branch at HEAD.

## Tests

```sh
python -m unittest discover -s tests -v
```

The tests use temporary repositories and a Textual headless pilot. Docker is optional.

Exports may include local usernames and paths. Existing files are never overwritten.
