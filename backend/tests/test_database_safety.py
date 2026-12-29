import pytest

from scripts.database_safety import (
    LOCAL_DATABASE_URL,
    RemoteDatabaseRefusedError,
    assert_database_target_allowed,
)


@pytest.mark.parametrize(
    "url",
    [
        LOCAL_DATABASE_URL,
        "postgresql+asyncpg://user:pass@127.0.0.1:5544/aipr_review",
        "postgresql+asyncpg://user:pass@[::1]:5544/aipr_review",
    ],
)
def test_local_database_targets_are_allowed(url: str) -> None:
    assert_database_target_allowed(url)


def test_remote_database_is_denied_without_explicit_acknowledgement() -> None:
    remote_url = "postgresql+asyncpg://user:pass@db.example.invalid/aipr_review"

    with pytest.raises(RemoteDatabaseRefusedError, match="--i-know-this-is-remote"):
        assert_database_target_allowed(remote_url)

    assert_database_target_allowed(remote_url, allow_remote=True)
