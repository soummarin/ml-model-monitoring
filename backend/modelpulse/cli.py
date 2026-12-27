"""Command line entry point: ``modelpulse <command>``."""

import argparse
import sys

from sqlalchemy import select

from modelpulse.config import get_settings
from modelpulse.db import session_factory
from modelpulse.logs import configure_logging
from modelpulse.models import Role, User
from modelpulse.security import hash_password


def bootstrap_admin() -> str:
    """Create the first admin from the environment. Does nothing if any admin exists."""
    s = get_settings()
    with session_factory()() as db:
        if db.scalar(select(User.id).where(User.role == Role.admin).limit(1)):
            return "An admin already exists; nothing changed."
        if not s.bootstrap_admin_email or not s.bootstrap_admin_password:
            raise SystemExit(
                "No admin exists. Set MODELPULSE_BOOTSTRAP_ADMIN_EMAIL and "
                "MODELPULSE_BOOTSTRAP_ADMIN_PASSWORD, then run this again."
            )
        if len(s.bootstrap_admin_password) < 12:
            raise SystemExit("MODELPULSE_BOOTSTRAP_ADMIN_PASSWORD needs at least 12 characters.")
        db.add(
            User(
                email=s.bootstrap_admin_email.lower(),
                role=Role.admin,
                password_hash=hash_password(s.bootstrap_admin_password),
            )
        )
        db.commit()
        return f"Created admin {s.bootstrap_admin_email.lower()}."


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="modelpulse")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("bootstrap", help="create the first admin from environment variables")
    worker = sub.add_parser("worker", help="execute queued monitoring runs")
    worker.add_argument("--once", action="store_true", help="exit when the queue is empty")
    sub.add_parser("consumer", help="ingest prediction events from Kafka")
    demo = sub.add_parser("demo", help="train the demo models and load them through the API")
    demo.add_argument("--api", default="http://localhost:8000")
    demo.add_argument("--cache-dir", default="./var/demo")
    args = parser.parse_args(argv)

    s = get_settings()
    configure_logging(s.log_level, s.log_json)
    if args.command == "bootstrap":
        sys.stdout.write(bootstrap_admin() + "\n")
    elif args.command == "worker":
        from modelpulse.worker import run

        run(once=args.once)
    elif args.command == "consumer":
        from modelpulse.stream import consume

        consume()
    elif args.command == "demo":
        from modelpulse.demo.seed import seed

        seed(args.api, args.cache_dir)


if __name__ == "__main__":
    main()
