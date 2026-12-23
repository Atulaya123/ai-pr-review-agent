"""Create truth-lane tables using SQLAlchemy metadata.

Defaults to the local Postgres database. Remote targets require both
``--database-url`` and ``--i-know-this-is-remote``.
"""

import argparse
import asyncio

from backend.database.models import Base
from backend.database.pricing import seed_initial_prices
from backend.database.session import get_engine
from backend.database.session import get_sessionmaker
from scripts.database_safety import (
    RemoteDatabaseRefusedError,
    add_database_target_arguments,
    configure_database_target,
)


async def initialize() -> None:
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with get_sessionmaker()() as session:
        await seed_initial_prices(session)
    print("tables created")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    add_database_target_arguments(parser)
    args = parser.parse_args()
    try:
        configure_database_target(args.database_url, allow_remote=args.i_know_this_is_remote)
    except RemoteDatabaseRefusedError as exc:
        parser.error(str(exc))
    asyncio.run(initialize())


if __name__ == "__main__":
    main()
