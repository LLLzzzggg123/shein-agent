"""Initialize product storage and display its current state."""

import argparse
import json
import sqlite3
from pathlib import Path

from .storage import ProductStore, initialize_schema, open_database


def main(argv=None):
    parser = argparse.ArgumentParser(description="初始化 O2 产品状态库并显示摘要")
    parser.add_argument("--db", type=Path, default=Path("var/product/product.sqlite"),
                        help="SQLite 文件路径（默认 var/product/product.sqlite）")
    args = parser.parse_args(argv)

    try:
        with open_database(args.db) as connection:
            version = initialize_schema(connection)
            connection.execute("BEGIN")
            summary = ProductStore(connection).summary()
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        parser.exit(1, f"audit_product: {error}\n")

    summary.update(db=str(args.db), schema_version=version, journal_mode="wal")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
