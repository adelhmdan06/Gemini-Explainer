"""CLI script to initialize or reset the SQLite database tables."""

import argparse
from pathlib import Path

from .database import create_db_engine, init_db, resolve_db_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Initialize the Gemini-Explainer SQLite database."
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="Optional path to the SQLite database file (defaults to db/explainer.db).",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Drop existing tables before recreating them.",
    )
    args = parser.parse_args(argv)

    target_path = resolve_db_path(args.db_path)
    db_engine = create_db_engine(target_path)
    try:
        init_db(db_engine, drop_existing=args.reset)
    finally:
        db_engine.dispose()

    action = "Reset and initialized" if args.reset else "Initialized"
    print(f"{action} database at: {target_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
