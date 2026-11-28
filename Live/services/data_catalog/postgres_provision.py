"""Provision a PostgreSQL database and role for ReEquity, from the command line.

ReEquity is local-first: it runs fully on SQLite and needs no PostgreSQL at all.
This helper exists only for operators who deliberately opt into Postgres.

WHY THIS IS A CLI AND NOT A BUTTON
Creating the database and role requires the PostgreSQL SUPERUSER password. The
Data Library used to accept it in a Dash input, which meant it travelled in a
normal callback payload and could land in browser devtools and server logs. The
superuser password is now read from the environment or an interactive prompt,
never from a web form and never from argv (argv is visible to any user on the
host via `ps`). See bd ReEquity-5ut.6.

USAGE

    # interactive prompt for the passwords (recommended)
    python -m services.data_catalog.postgres_provision

    # non-interactive, e.g. in a provisioning script
    PGPASSWORD_SUPERUSER=... REEQUITY_APP_PASSWORD=... \
        python -m services.data_catalog.postgres_provision --no-prompt

    # inspect what would happen
    python -m services.data_catalog.postgres_provision --dry-run
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from services.data_catalog.postgres_setup_service import (
    normalize_credentials,
    result_as_dict,
    setup_or_repair_database,
    validate_setup_identifiers,
)

SUPERUSER_PASSWORD_ENV = "PGPASSWORD_SUPERUSER"
APP_PASSWORD_ENV = "REEQUITY_APP_PASSWORD"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m services.data_catalog.postgres_provision",
        description=(
            "Create or repair the ReEquity PostgreSQL database, role and schema. "
            "Optional: ReEquity runs on SQLite by default."
        ),
        epilog=(
            "Passwords are NEVER accepted as command-line arguments, because "
            "argv is visible to other users via ps. Use the environment "
            f"({SUPERUSER_PASSWORD_ENV}, {APP_PASSWORD_ENV}) or the prompt."
        ),
    )
    parser.add_argument("--host", default=os.environ.get("ALGOTRADER_DB_HOST", "localhost"))
    parser.add_argument("--port", default=os.environ.get("ALGOTRADER_DB_PORT", "5432"))
    parser.add_argument("--database", default=os.environ.get("ALGOTRADER_DB_NAME", "algotrader"))
    parser.add_argument("--schema", default=os.environ.get("ALGOTRADER_DB_SCHEMA", "algotrader"))
    parser.add_argument("--app-user", default=os.environ.get("ALGOTRADER_DB_USER", "algotrader_app"))
    parser.add_argument(
        "--admin-user",
        default=os.environ.get("ALGOTRADER_DB_ADMIN_USER", "postgres"),
        help="PostgreSQL superuser that owns CREATE DATABASE / CREATE ROLE.",
    )
    parser.add_argument(
        "--no-prompt",
        action="store_true",
        help=(
            "Never prompt. Requires both passwords in the environment; exits "
            "non-zero if either is missing."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate identifiers and report the plan without connecting.",
    )
    return parser


def _read_secret(env_var: str, prompt: str, *, allow_prompt: bool) -> str:
    """Read a password from the environment, else prompt. Never from argv."""
    value = os.environ.get(env_var)
    if value:
        return value
    if not allow_prompt:
        return ""
    if not sys.stdin.isatty():
        # Prompting a non-tty would hang a provisioning script forever.
        return ""
    return getpass.getpass(prompt)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    allow_prompt = not args.no_prompt

    admin_password = _read_secret(
        SUPERUSER_PASSWORD_ENV,
        f"PostgreSQL superuser ({args.admin_user}) password: ",
        allow_prompt=allow_prompt and not args.dry_run,
    )
    app_password = _read_secret(
        APP_PASSWORD_ENV,
        f"Password to set for application role {args.app_user}: ",
        allow_prompt=allow_prompt and not args.dry_run,
    )

    creds = normalize_credentials(
        host=args.host,
        port=args.port,
        database=args.database,
        schema=args.schema,
        app_user=args.app_user,
        app_password=app_password,
        admin_user=args.admin_user,
        admin_password=admin_password,
    )

    try:
        validate_setup_identifiers(creds)
    except Exception as exc:
        print(f"invalid identifier: {exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        print("DRY RUN - nothing will be created and no connection is made.")
        print(f"  host        : {creds.host}:{creds.port}")
        print(f"  database    : {creds.database}")
        print(f"  schema      : {creds.schema}")
        print(f"  app role    : {creds.app_user}")
        print(f"  superuser   : {creds.admin_user}")
        print(f"  {SUPERUSER_PASSWORD_ENV} set: {bool(admin_password)}")
        print(f"  {APP_PASSWORD_ENV} set: {bool(app_password)}")
        return 0

    missing = [
        name
        for name, value in (
            (SUPERUSER_PASSWORD_ENV, admin_password),
            (APP_PASSWORD_ENV, app_password),
        )
        if not value
    ]
    if missing:
        print(
            "missing password(s): " + ", ".join(missing) +
            ("\nRunning with --no-prompt or without a TTY requires them in the "
             "environment."),
            file=sys.stderr,
        )
        return 2

    result = setup_or_repair_database(creds)
    payload = result_as_dict(result)

    for message in payload.get("messages") or []:
        print(message)
    if not result.ok:
        print(f"FAILED: {payload.get('error')}", file=sys.stderr)
        return 1

    print("OK: database, role and schema are provisioned.")
    print(
        "Point ReEquity at it by exporting ALGOTRADER_DB_BACKEND=postgres plus "
        "ALGOTRADER_DB_HOST/PORT/NAME/USER/PASSWORD/SCHEMA."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
