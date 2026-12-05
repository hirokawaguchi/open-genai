"""Import a vetted local snapshot: python -m app.import_snapshot --db DB --manifest JSON."""

import argparse
import json

from .catalog import CatalogError, import_snapshot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", "--db-path", required=True, help="SQLite database for one scope")
    parser.add_argument("--manifest", required=True, help="Versioned local JSON manifest")
    args = parser.parse_args(argv)
    try:
        result = import_snapshot(args.db, args.manifest)
    except CatalogError as exc:
        parser.exit(1, f"Import failed: {exc}\n")
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
