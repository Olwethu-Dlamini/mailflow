"""Commands for the server: accounts, e.g. the first admin, and the label set the AI starts with.

    docker compose exec mailflow mailflow user add --email you@example.com --name You --admin
    docker compose exec mailflow mailflow user count --active
    docker compose exec mailflow mailflow labels set --preset support
    docker compose exec -it mailflow mailflow user delete someone@example.com

Passwords are typed at a prompt (twice), never given as an argument, so they stay out of the shell history.
"""

import argparse
import getpass
import json
import os
import sys
import time

from . import auth, sorting
from .store import Store


def _ask_password() -> str:
    while True:
        first = getpass.getpass("New password: ")
        try:
            auth.check_password_rule(first)
        except ValueError as error:
            print(error)
            continue
        if getpass.getpass("Again: ") == first:
            return first
        print("The two passwords differ, try again.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mailflow")
    groups = parser.add_subparsers(dest="group", required=True)
    user = groups.add_parser("user", help="manage accounts").add_subparsers(dest="action", required=True)
    add = user.add_parser("add", help="create an account")
    add.add_argument("--email", required=True)
    add.add_argument("--name", required=True)
    add.add_argument("--admin", action="store_true", help="may manage accounts")
    for action in ("reset", "disable", "enable"):
        user.add_parser(action, help=f"{action} an account").add_argument("--email", required=True)
    user.add_parser("list", help="list accounts")
    user.add_parser("count", help="how many accounts there are").add_argument(
        "--active", action="store_true", help="only those not disabled (what billing counts)")
    user.add_parser("delete", help="delete an account and what is kept about it (asks first)").add_argument("email")
    labels = groups.add_parser("labels", help="the labels the AI sorts with").add_subparsers(dest="action", required=True)
    labels.add_parser("set", help="start from a label set (the installer runs it; n8n gets the same set)").add_argument(
        "--preset", required=True, choices=sorted(sorting.PRESETS))
    args = parser.parse_args(argv)

    store = Store(os.environ.get("DB_PATH", "/data/mailflow.db"))
    if args.group == "labels":
        store.save_sorting(json.dumps(sorting.to_json(sorting.PRESETS[args.preset])), None, time.time())
        print(f"Labels: {sorting.PRESET_NAMES[args.preset]}")
        return 0
    if args.action == "list":
        for u in store.list_users():
            flags = ", ".join(f for f, on in (("admin", u.is_admin), ("disabled", not u.active)) if on)
            print(f"{u.email}\t{u.name}\t{flags}")
        return 0
    if args.action == "count":
        print(sum(1 for u in store.list_users() if u.active or not args.active))
        return 0
    if args.action == "add":
        try:
            name = auth.check_name(args.name)
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        if store.user_by_email(args.email):
            print(f"{args.email.strip().lower()} already has an account", file=sys.stderr)
            return 1
        store.add_user(args.email, name, auth.hash_password(_ask_password()), args.admin)
        print(f"Added {args.email.strip().lower()}")
        return 0

    found = store.user_by_email(args.email)
    if found is None:
        print(f"No account for {args.email}", file=sys.stderr)
        return 1
    if args.action == "delete":
        typed = input(f"Delete {found.name} <{found.email}> for good? Emails they hold go back to the queue. Type the email address to confirm: ")
        if typed.strip().lower() != found.email:
            print("Not deleted.", file=sys.stderr)
            return 1
        try:
            freed = store.delete_user(found.id, time.time())
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        print(f"Deleted {found.email}; {len(freed)} emails went back to the queue")
        return 0
    if args.action == "reset":
        store.set_password(found.id, auth.hash_password(_ask_password()))
    else:
        store.set_active(found.id, args.action == "enable")
    print(f"{args.action.capitalize()}: {found.email}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
