import argparse
import os
import sqlite3
import sys
from pathlib import Path

from pydantic import ValidationError
from waitress import serve

from .book import Book, verify_audit
from .demo import load_sample
from .domain import MAX_IMPORT, BookError, decode, packed
from .web import app_for


def main():
    parser = argparse.ArgumentParser(prog="settlequarry")
    parser.add_argument("--db", type=Path, default=Path("quarry.sqlite"))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    person = sub.add_parser("user")
    person.add_argument("name")
    person.add_argument("role", choices=("analyst", "checker", "auditor"))
    person.add_argument("token_file", type=Path)
    sub.add_parser("demo")
    sub.add_parser("import").add_argument("file", type=Path)
    sub.add_parser("freeze")
    sub.add_parser("report")
    sub.add_parser("audit")
    sub.add_parser("show").add_argument("case")
    verify = sub.add_parser("verify-audit")
    verify.add_argument("file", type=Path)
    verify.add_argument("--head")
    web = sub.add_parser("serve")
    web.add_argument("--port", type=int, default=8058)
    args = parser.parse_args()
    book = Book(args.db)
    try:
        if args.command == "init":
            book.init()
        elif args.command == "user":
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(args.token_file, flags, 0o600), "w") as stream:
                stream.write(book.add_user(args.name, args.role) + "\n")
        elif args.command == "serve":
            secret = os.environ.get("SETTLEQUARRY_SESSION_KEY", "")
            if not 1024 <= args.port <= 65535 or not 32 <= len(secret) <= 128:
                raise BookError(
                    "set a random session key of at least 32 characters and choose a local port"
                )
            serve(
                app_for(book, secret),
                host="127.0.0.1",
                port=args.port,
                threads=2,
                connection_limit=20,
                max_request_body_size=MAX_IMPORT + 65536,
                channel_timeout=20,
            )
        elif args.command == "verify-audit":
            limit = 64 * 1024 * 1024
            with args.file.open("rb") as stream:
                data = decode(stream.read(limit + 1), limit)
            if not verify_audit(data, args.head):
                raise BookError("audit export differs from its chain or external anchor")
            print(packed({"verified": True, "head": data["head"], "events": len(data["events"])}))
        else:
            actor = book.auth(
                os.environ.get("SETTLEQUARRY_ACTOR", ""), os.environ.get("SETTLEQUARRY_TOKEN", "")
            )
            match args.command:
                case "demo":
                    result = {"scope": load_sample(book, actor)}
                case "import":
                    with args.file.open("rb") as stream:
                        result = book.ingest(actor, stream.read(MAX_IMPORT + 1))
                case "freeze":
                    result = {"scope": book.freeze(actor)}
                case "report":
                    result = book.report()
                case "show":
                    result = book.case(args.case)
                case "audit":
                    if actor[1] not in ("checker", "auditor"):
                        raise BookError("checker or auditor role required to export an audit")
                    result = book.audit()
            print(packed(result))
    except (OSError, sqlite3.Error, BookError, ValidationError) as exc:
        print(f"settlequarry: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
