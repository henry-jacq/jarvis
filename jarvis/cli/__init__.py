"""The `jarvis` command: one entry point for every part of Jarvis.

    jarvis serve       run the engine service (REST API, embedded worker and scheduler)
    jarvis desktop     open the Jarvis desktop app (Holodesk HUD)
    jarvis mcp         run the MCP server for Claude Desktop (stdio)
    jarvis worker      run an extra background worker process
    jarvis db init     create the database and tables
    jarvis db seed     load demo agents, workflows and projects
    jarvis admin ...   approvals, queue, jobs, memory and schedules from the terminal

Heavy modules (Qt, FastAPI, SQLAlchemy models) are imported only by the command that needs them.
"""

from __future__ import annotations

import argparse
import sys

from jarvis import __version__

# Commands with their own argument parsers: everything after the command name is passed through.
_PASS_THROUGH = {"desktop", "worker", "admin"}


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="jarvis", description="Jarvis: agent runtime and desktop assistant.")
    p.add_argument("--version", action="version", version=f"jarvis {__version__}")
    sub = p.add_subparsers(dest="command", metavar="<command>", required=True)

    serve = sub.add_parser("serve", help="run the engine service (REST API, worker and scheduler)")
    serve.add_argument("--host", help="interface to bind (default: HOST from settings)")
    serve.add_argument("--port", type=int, help="port to listen on (default: PORT from settings)")
    serve.add_argument("--reload", action="store_true", help="restart when code changes (development)")

    sub.add_parser("desktop", help="open the Jarvis desktop HUD (run `jarvis desktop --help` for options)")
    sub.add_parser("mcp", help="run the MCP server for Claude Desktop over stdio")
    sub.add_parser("worker", help="run an extra background worker (run `jarvis worker --help` for options)")

    db = sub.add_parser("db", help="database setup")
    db_sub = db.add_subparsers(dest="db_command", metavar="<action>", required=True)
    db_sub.add_parser("init", help="create the database (MySQL) and all tables")
    db_sub.add_parser("seed", help="load demo agents, workflows, schedules and projects")

    sub.add_parser("admin", help="administer approvals, queue, jobs, memory and schedules")
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    if argv and argv[0] in _PASS_THROUGH:
        command, rest = argv[0], argv[1:]
        if command == "desktop":
            from jarvis.desktop.app import main as desktop_main

            return desktop_main(rest)
        if command == "worker":
            from jarvis.engine.jobs.worker import main as worker_main

            worker_main(rest)
            return 0
        from jarvis.cli.admin import main as admin_main

        admin_main(rest)
        return 0

    args = _parser().parse_args(argv)

    if args.command == "serve":
        import uvicorn

        from jarvis.kernel.config import settings

        uvicorn.run(
            "jarvis.service.app:app",
            host=args.host or settings.HOST,
            port=args.port or settings.PORT,
            reload=args.reload,
        )
        return 0

    if args.command == "mcp":
        from jarvis.mcp.server import main as mcp_main

        mcp_main()
        return 0

    if args.command == "db":
        if args.db_command == "init":
            from jarvis.engine.bootstrap import init_db

            init_db()
        else:
            from jarvis.engine.demo_seed import seed_demo_data

            seed_demo_data()
        return 0

    raise AssertionError(f"unhandled command {args.command!r}")  # argparse rejects unknown commands
