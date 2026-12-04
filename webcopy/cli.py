import argparse
import json
import sys
from pathlib import Path
from .engine import Archive, Options
from . import __version__


def atomic_status(path, state):
    path = Path(path)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state), encoding="utf-8")
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description="Web Copy Lite — archive authorized public websites")
    parser.add_argument("url", nargs="?")
    parser.add_argument("--version", action="version", version="Web Copy Lite " + __version__)
    parser.add_argument("--serve", action="store_true", help="Open the local browser interface; no PHP required")
    parser.add_argument("--no-browser", action="store_true", help="Print the interface URL without opening a browser")
    parser.add_argument("--port", type=int, default=0, help="Interface port (default: an available local port)")
    parser.add_argument("--data-dir", type=Path, help="Desktop archive storage directory")
    parser.add_argument("--output", default="output/archive")
    parser.add_argument("--depth", type=int, default=2)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--delay", type=float, default=0.5)
    parser.add_argument("--max-resources", type=int, default=500)
    parser.add_argument("--user-agent", default=Options.user_agent)
    parser.add_argument("--ignore-robots", action="store_true", help="Use only with site owner's explicit authorization")
    parser.add_argument("--render", action="store_true", help="Capture a rendered DOM with optional Playwright")
    parser.add_argument("--job", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    status_path = None
    try:
        if args.serve or (not args.url and not args.job):
            if args.url or args.job:
                parser.error("--serve cannot be combined with a URL or --job")
            if not 0 <= args.port <= 65535:
                parser.error("port must be between 0 and 65535")
            from .desktop import serve
            return serve(args.port, not args.no_browser, args.data_dir)
        if args.job:
            config = json.loads(args.job.read_text(encoding="utf-8"))
            options = Options(**config["options"])
            output = args.job.parent
            status_path = output / "status.json"
        else:
            if not args.url:
                parser.error("url is required")
            options = Options(args.url, depth=args.depth, workers=args.workers, delay=args.delay,
                              max_resources=args.max_resources, user_agent=args.user_agent,
                              respect_robots=not args.ignore_robots, render=args.render)
            output = Path(args.output)
        def progress(state):
            if status_path:
                atomic_status(status_path, state)
            else:
                print("\r{} {}%: {} copied · {} failed · {} queued · {} active".format(
                    state["status"], state["progress_percent"], state["copied"], state["failed"],
                    state["queued"], len(state["active"])), end="", flush=True)
        archive = Archive(options, output, progress=progress)
        result = archive.run()
        if not status_path:
            print("\nArchive: {}".format(result.resolve()))
        return 0
    except Exception as exc:
        if status_path:
            state = archive.state() if "archive" in locals() else {"copied": 0, "failed": 0, "logs": []}
            state.update(status="blocked" if state.get("status") == "blocked" else "failed", active=[], error=str(exc))
            atomic_status(status_path, state)
        print("\nError: {}".format(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
