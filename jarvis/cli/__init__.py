"""The `jarvis` command: one entry point for every part of Jarvis.

    jarvis serve       run the engine service (REST API, events, embedded worker and scheduler)
    jarvis status      is the service running? show its counts
    jarvis token       print the service token (for curl and other HTTP clients)
    jarvis ask "..."   ask the assistant; prints the reply as it streams, then the outcome
    jarvis desktop     open the Jarvis desktop app (Holodesk HUD)
    jarvis mcp         run the MCP server for Claude Desktop (stdio)
    jarvis worker      run an extra background worker process
    jarvis db init     create the database (MySQL) and bring the schema up to date
    jarvis db upgrade  apply pending migrations
    jarvis db seed     load demo agents, workflows and projects
    jarvis secrets     keep API keys in the OS keyring (set, delete, list, import)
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

    sub.add_parser("status", help="show whether the engine service is running, with its counts")
    sub.add_parser("token", help="print the service token that REST and WebSocket clients present")
    ask = sub.add_parser("ask", help="ask the assistant (starts the service if needed) and print its reply")
    ask.add_argument("text", nargs="+", help="what to say")
    ask.add_argument("--conversation", help="continue this conversation id")
    ask.add_argument("--timeout", type=float, default=120.0, help="seconds to wait for the reply (default 120)")

    connectors = sub.add_parser("connectors", help="list connectors, or run one action")
    con_sub = connectors.add_subparsers(dest="connectors_command", metavar="<action>")
    con_sub.add_parser("list", help="show each connector, its state and its actions (the default)")
    con_run = con_sub.add_parser("run", help="run an action; anything with an effect waits for the desktop")
    con_run.add_argument("name", help="the action, for example system_volume")
    con_run.add_argument("args", nargs="*", metavar="key=value", help="its arguments")

    sub.add_parser("desktop", help="open the Jarvis desktop HUD (run `jarvis desktop --help` for options)")
    sub.add_parser("mcp", help="run the MCP server for Claude Desktop over stdio")
    sub.add_parser("worker", help="run an extra background worker (run `jarvis worker --help` for options)")

    db = sub.add_parser("db", help="database setup")
    db_sub = db.add_subparsers(dest="db_command", metavar="<action>", required=True)
    db_sub.add_parser("init", help="create the database (MySQL) and bring the schema up to date")
    db_sub.add_parser("upgrade", help="apply pending migrations")
    db_sub.add_parser("seed", help="load demo agents, workflows, schedules and projects")
    revision = db_sub.add_parser("revision", help="(development) generate a migration from model changes")
    revision.add_argument("-m", "--message", required=True)

    secrets = sub.add_parser("secrets", help="keep API keys in the OS keyring")
    sec_sub = secrets.add_subparsers(dest="secrets_command", metavar="<action>", required=True)
    sec_set = sec_sub.add_parser("set", help="store a secret (prompts for the value, or reads it from stdin)")
    sec_set.add_argument("name", help="for example GEMINI_API_KEY")
    sec_del = sec_sub.add_parser("delete", help="remove a secret from the keyring")
    sec_del.add_argument("name")
    sec_sub.add_parser("list", help="show where each known secret comes from (never the value)")
    sec_imp = sec_sub.add_parser("import", help="move API keys and tokens from .env into the keyring")
    sec_imp.add_argument("--env-file", help="the .env file to read (default: the repo's .env)")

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
        return _serve(args)

    if args.command == "status":
        return _status()

    if args.command == "token":
        from jarvis.service.auth import service_token

        print(service_token())
        return 0

    if args.command == "ask":
        return _ask(args)

    if args.command == "connectors":
        return _connectors(args)

    if args.command == "mcp":
        from jarvis.mcp.server import main as mcp_main

        mcp_main()
        return 0

    if args.command == "db":
        return _db(args)

    if args.command == "secrets":
        return _secrets(args)

    raise AssertionError(f"unhandled command {args.command!r}")  # argparse rejects unknown commands


_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from jarvis.kernel.config import settings
    from jarvis.service.lock import ServiceLock, read_service_info

    host = args.host or settings.HOST
    port = args.port or settings.PORT
    lock = ServiceLock()
    if not lock.acquire(host, port):
        info = read_service_info() or {}
        where = f" (pid {info['pid']} on {info.get('host')}:{info.get('port')})" if info.get("pid") else ""
        print(f"Jarvis service is already running{where}.", file=sys.stderr)
        return 1
    if host not in _LOOPBACK:
        print(f"Note: listening on {host}, reachable from other machines; requests still need the token.", file=sys.stderr)
    try:
        uvicorn.run("jarvis.service.app:app", host=host, port=port, reload=args.reload)
    finally:
        lock.release()
    return 0


def _status() -> int:
    from jarvis.client import ApiError, JarvisClient, ServiceUnavailable

    with JarvisClient() as client:
        try:
            health = client.health()
        except (ServiceUnavailable, ApiError):
            print(f"Jarvis service is not running (expected at {client.base_url}).")
            return 1
        print(f"Jarvis service {health.get('version', '?')} is running at {client.base_url} (pid {health.get('pid', '?')}).")
        try:
            status = client.status()
        except ApiError as exc:
            print(f"Counts unavailable: {exc.detail}")
            return 1
    workers = status.get("workers") or {}
    print(f"  agents {status['agents']}, workflows {status['workflows']}, projects {status['projects']}")
    print(f"  jobs {status['total_jobs']} ({status['pending_jobs']} pending), approvals waiting {status['pending_approvals']}")
    print(f"  schedules active {status['active_schedules']}, worker processes {workers.get('active_count', 0)}")
    return 0


def _connectors(args: argparse.Namespace, client=None) -> int:
    """List connectors, or run one action (`client` is for tests)."""
    from jarvis.client import ApiError, JarvisClient, ServiceUnavailable, ensure_service

    pairs = [item.partition("=") for item in getattr(args, "args", [])]
    if bad := [key for key, equals, _ in pairs if not (key and equals)]:
        print(f"jarvis connectors: write arguments as key=value, not {bad[0]!r}", file=sys.stderr)
        return 2
    own = client is None
    try:
        if own:
            ensure_service()
            client = JarvisClient()
        if args.connectors_command != "run":
            for connector in client.connectors():
                detail = f": {connector.detail}" if connector.detail else ""
                print(f"{connector.name} [{connector.state}]{detail}")
                for action in connector.actions:
                    note = " (confirmed on the desktop)" if action.effect != "none" else ""
                    print(f"  {action.name}{note}: {action.description}")
            return 0
        done = client.run_connector(args.name, {key: value for key, _, value in pairs}, source="cli")
        print(done.text)
        for item in done.items:
            print("  " + "  ".join(part for part in (item.title, item.subtitle) if part))
        if done.link:
            print(f"  {done.link}")
        return 1 if done.status == "failed" else 0
    except (ServiceUnavailable, ApiError) as exc:
        print(f"jarvis connectors: {exc}", file=sys.stderr)
        return 1
    finally:
        if own and client is not None:
            client.close()


def _ask(args: argparse.Namespace, client=None, events=None) -> int:
    """Ask, then follow the event stream for this reply: text as it streams, then the outcome.

    `client` and `events` (a callable giving an iterable of events) are for tests; by default
    the service is started if needed and its /events stream is followed from its replay.
    """
    from jarvis.client import ApiError, JarvisClient, ServiceUnavailable, ensure_service

    own = client is None
    try:
        if own:
            ensure_service()
            client = JarvisClient()
        accepted = client.ask(" ".join(args.text), conversation_id=args.conversation, source="cli")
        stream = events() if events is not None else _sync_events(client, args.timeout)
        return _print_reply(stream, accepted.reply_id)
    except (ServiceUnavailable, ApiError, TimeoutError) as exc:
        print(f"jarvis ask: {exc}", file=sys.stderr)
        return 1
    finally:
        if own and client is not None:
            client.close()


def _sync_events(client, timeout: float):
    """The client's async event stream as a blocking iterator, ending after `timeout` seconds."""
    import asyncio
    import queue
    import threading

    items: queue.Queue = queue.Queue()
    done = object()

    def pump() -> None:
        async def run() -> None:
            try:
                async for event in client.events():
                    items.put(event)
            except Exception as exc:  # noqa: BLE001 - surfaced to the reader
                items.put(exc)
            finally:
                items.put(done)

        asyncio.run(run())

    threading.Thread(target=pump, daemon=True, name="jarvis-ask-events").start()
    import time

    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"no reply within {timeout:g} seconds")
        try:
            item = items.get(timeout=remaining)
        except queue.Empty:
            continue
        if item is done:
            return
        if isinstance(item, Exception):
            raise item
        yield item


def _print_reply(stream, reply_id: str) -> int:
    from jarvis.kernel.events import AssistantReply

    pending: dict[int, AssistantReply] = {}
    expected = 0
    for event in stream:
        if not isinstance(event, AssistantReply) or event.reply_id != reply_id:
            continue
        pending[event.seq] = event
        while expected in pending:  # print in seq order
            part = pending.pop(expected)
            expected += 1
            if part.delta:
                sys.stdout.write(part.delta)
                sys.stdout.flush()
            if part.done:
                sys.stdout.write("\n")
                if part.outcome:
                    print(part.outcome)
                if part.error:
                    print(f"error: {part.error}", file=sys.stderr)
                    return 1
                return 0
    print("jarvis ask: the event stream ended before the reply finished.", file=sys.stderr)
    return 1


def _db(args: argparse.Namespace) -> int:
    if args.db_command == "init":
        from jarvis.engine.bootstrap import init_db

        init_db()
    elif args.db_command == "upgrade":
        from jarvis.engine.bootstrap import prepare_database

        outcome = prepare_database()
        print("Existing database adopted by migrations." if outcome == "stamped" else "Database is up to date.")
    elif args.db_command == "revision":
        from alembic import command

        from jarvis.engine.bootstrap import alembic_config

        command.revision(alembic_config(), message=args.message, autogenerate=True)
    else:
        from jarvis.engine.demo_seed import seed_demo_data

        seed_demo_data()
    return 0


def _secrets(args: argparse.Namespace) -> int:
    from jarvis.kernel import secrets

    if args.secrets_command == "set":
        if sys.stdin.isatty():
            import getpass

            value = getpass.getpass(f"{args.name}: ")
        else:
            value = sys.stdin.readline().rstrip("\r\n")
        if not value:
            print("Nothing stored: the value was empty.", file=sys.stderr)
            return 1
        secrets.set_secret(args.name, value)
        print(f"Stored {args.name} in the OS keyring.")
        return 0
    if args.secrets_command == "delete":
        removed = secrets.delete_secret(args.name)
        print(f"Removed {args.name}." if removed else f"{args.name} was not in the keyring.")
        return 0
    if args.secrets_command == "list":
        from jarvis.engine.connectors.google_sign_in import CLIENT_ID, CLIENT_SECRET
        from jarvis.engine.llm.registry import api_key_names

        names = [*api_key_names(), CLIENT_ID, CLIENT_SECRET, *secrets.dotenv_secret_names()]
        for status in secrets.secret_status(names):
            print(f"{status.name:<24} {status.source}")
        return 0
    env_file = args.env_file or secrets.ENV_FILE
    moved = secrets.import_from_dotenv(env_file)
    if moved:
        print(f"Moved {', '.join(moved)} from {env_file} into the OS keyring.")
    else:
        print(f"No API keys or tokens found in {env_file}.")
    return 0
