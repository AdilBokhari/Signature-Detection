"""Apply versioned PostgreSQL migrations before starting API replicas."""

from alembic import command
from alembic.config import Config

from app.settings import ROOT


def main() -> None:
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    print("PostgreSQL migrations are current.")


if __name__ == "__main__":
    main()
