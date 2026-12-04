import argparse
import json
import sys
from pathlib import Path

import psycopg
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.retail.config import GeneratorConfig
from app.retail.database import retail_engine
from app.retail.pipeline import seed_database
from app.retail.validation import validate_database


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate or validate InsightForge's synthetic retail dataset.")
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("generate", help="Seed empty tables or verify the identical existing dataset.")
    validate = commands.add_parser("validate", help="Run read-only checks on PostgreSQL.")
    for command in (generate, validate):
        command.add_argument("--config", type=Path, help="JSON configuration. The built-in settings are used by default.")
    generate.add_argument(
        "--metadata", default=".retail-private/scenario-metadata.json",
        help="Private output file, or '-' for metadata on stdout and the summary on stderr.",
    )
    args = parser.parse_args()

    try:
        config = (
            GeneratorConfig.model_validate_json(args.config.read_text(encoding="utf-8-sig"))
            if args.config else GeneratorConfig()
        )
        engine = retail_engine()
        try:
            if args.command == "generate":
                path = None if args.metadata == "-" else Path(args.metadata)
                outcome, report, content = seed_database(engine, config, path)
                summary = {"outcome": outcome, "validation": report.as_dict()}
                if path is None:
                    sys.stdout.buffer.write(content)
                    print(json.dumps(summary, indent=2), file=sys.stderr)
                else:
                    print(json.dumps(summary | {"metadata": str(path)}, indent=2))
            else:
                with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
                    with connection.begin():
                        connection.execute(text("SET TRANSACTION READ ONLY"))
                        report = validate_database(connection, config)
                print(json.dumps(report.as_dict(), indent=2))
            return 0 if report.valid else 1
        finally:
            engine.dispose()
    except (OSError, ValueError, psycopg.Error, SQLAlchemyError) as error:
        print(f"Retail pipeline error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
