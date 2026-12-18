import argparse
from pathlib import Path
from .ui import TermScope
from . import __version__

def main():
    parser = argparse.ArgumentParser(description="Keyboard-driven local system monitor")
    parser.add_argument("--version", action="version", version=f"TermScope {__version__}")
    parser.add_argument("--repo", default=str(Path.cwd()), help="Git repository or directory within it")
    parser.add_argument("--interval", type=float, default=2.0, help="Refresh interval in seconds (minimum 1)")
    parser.add_argument("--no-docker", action="store_true", help="Skip Docker polling")
    args = parser.parse_args()
    if args.interval < 1: parser.error("--interval must be at least 1 second")
    TermScope(args.repo, args.interval, not args.no_docker).run()

if __name__ == "__main__": main()
