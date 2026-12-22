import argparse
import os
from database import engine
from sqlalchemy import text


def reset_tables() -> None:
    parser = argparse.ArgumentParser(description="Drop document and conversation tables in non-production environments.")
    parser.add_argument("--confirm", action="store_true", help="Confirm destructive table drop.")
    args = parser.parse_args()

    if os.getenv("ENVIRONMENT", "").lower() == "production" or os.getenv("RENDER"):
        raise RuntimeError("Refusing to drop tables in production environment.")
    if not args.confirm:
        raise SystemExit("Pass --confirm to drop conversations and documents tables.")

    with engine.connect() as conn:
        conn.execute(text("DROP TABLE IF EXISTS conversations"))
        conn.execute(text("DROP TABLE IF EXISTS documents"))
        conn.commit()
        print("Tables dropped successfully!")


if __name__ == "__main__":
    reset_tables()
