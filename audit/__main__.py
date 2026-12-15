"""Command line: ``python -m audit verify [--org <id>]``. Exit code 1 when a chain is broken."""

from __future__ import annotations

import argparse
import sys

from audit.chain import chain_for
from audit.verify import verify, verify_all
from core.db.session import new_session


def main(argv: list[str]) -> int:
    """Verify one org's chain, or all of them, and print one line per chain."""
    parser = argparse.ArgumentParser(prog="python -m audit")
    command = parser.add_subparsers(required=True).add_parser("verify", help="recompute the hash chains")
    command.add_argument("--org", help="check only this org's chain")
    args = parser.parse_args(argv)
    with new_session() as db:
        results = [verify(db, chain_for(args.org))] if args.org else verify_all(db)
    for r in results:
        print(f"{r.chain_id}: " + (f"ok, {r.checked_rows} events" if r.ok else f"BROKEN at seq {r.first_broken_seq}"))
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
