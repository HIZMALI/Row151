"""Run with python -m row151.cli COMMAND [CASE]."""
import argparse
import json
import os
from pathlib import Path
import sqlite3

from .box import Box, Unavailable
from .pack import CASES, ROOT
from .personal import Instructor, ReviewNeeded
from .sources import Connector, source


def main():
    parser = argparse.ArgumentParser(description="Private Row 151 instructor tools", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("sync")
    for command in ("audit", "approve", "export", "recheck"):
        commands.add_parser(command).add_argument("case", choices=CASES)
    args = parser.parse_args()
    try:
        provider = source()
        if isinstance(provider, Connector):
            provider = Box.configured(export=args.command == "export")
        state = Path(os.getenv("ROW151_STATE", ROOT / ".state")).resolve()
        if state.is_relative_to(ROOT / "row151" / "static"):
            raise ValueError("Private directory required")
        instructor = Instructor(state, provider)
        if args.command == "sync":
            pack = instructor.sync()
            print(f"Verified course v{pack.version} with {len(pack.students)} students.")
        elif args.command == "export":
            print(instructor.export(args.case))
        else:
            run = instructor.approve if args.command == "approve" else instructor.audit
            finding = run(args.case)
            data = finding.summary()
            print(json.dumps({k: v for k, v in data.items() if k not in ("queries", "labels")}, indent=2))
            if args.command == "approve":
                print("Verified test accepted. Export is a separate action.")
    except ReviewNeeded as error:
        parser.exit(1, str(error) + "\n")
    except (Unavailable, OSError, ValueError, sqlite3.Error):
        parser.exit(1, "Could not verify the source or report. Check private configuration and retry.\n")


if __name__ == "__main__":
    main()
