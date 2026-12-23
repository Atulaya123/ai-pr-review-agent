"""Default-deny database target selection for local evaluation and init scripts."""

import os
from argparse import ArgumentParser
from sqlalchemy.engine import make_url

from backend.core.config import Settings, get_settings
from backend.database.session import get_engine, get_sessionmaker

LOCAL_DATABASE_URL = "postgresql+asyncpg://postgres:postgres@localhost:5544/aipr_review"
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


class RemoteDatabaseRefusedError(ValueError):
    """A CLI selected a non-local database without explicit acknowledgement."""


def assert_database_target_allowed(database_url: str, *, allow_remote: bool = False) -> None:
    host = make_url(database_url).host
    if host is not None and host.lower() not in _LOOPBACK_HOSTS and not allow_remote:
        raise RemoteDatabaseRefusedError(
            "refusing a non-local database target; pass --i-know-this-is-remote "
            "only when remote access is intentional"
        )


def add_database_target_arguments(parser: ArgumentParser) -> None:
    parser.add_argument(
        "--database-url",
        default=LOCAL_DATABASE_URL,
        help="database URL (defaults to the local aipr_review database)",
    )
    parser.add_argument(
        "--i-know-this-is-remote",
        action="store_true",
        help="allow --database-url to target a non-local host",
    )


def configure_database_target(database_url: str, *, allow_remote: bool = False) -> Settings:
    assert_database_target_allowed(database_url, allow_remote=allow_remote)
    os.environ["TIGER_DATABASE_URL"] = database_url
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    return get_settings()
