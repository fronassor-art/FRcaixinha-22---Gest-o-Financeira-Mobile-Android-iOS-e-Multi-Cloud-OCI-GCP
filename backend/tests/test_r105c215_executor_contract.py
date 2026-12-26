from uuid import UUID
import pytest

from app.v23_transaction import (
    _valid_call_shape,
    V23_READ_STATEMENTS_SUCCESSOR,
)
from app.v23_member_obligations_read import STATEMENT

TOKEN = "a" * 64
T, C, M = (UUID(int=n) for n in range(1, 4))


@pytest.mark.parametrize("cycle,member", [
    (None, None),
    (C, None),
    (None, M),
    (C, M),
])
def test_exact_read_shape(cycle, member):
    assert _valid_call_shape(
        STATEMENT,
        (TOKEN, T, 2026, cycle, member),
        read_only=True,
    )


@pytest.mark.parametrize("args", [
    ("short", T, 2026, None, None),
    (TOKEN, UUID(int=0), 2026, None, None),
    (TOKEN, T, True, None, None),
    (TOKEN, T, 2019, None, None),
    (TOKEN, T, 2101, None, None),
    (TOKEN, T, "2026", None, None),
    (TOKEN, T, 2026, str(C), None),
    (TOKEN, T, 2026, None, str(M)),
    (TOKEN, T, 2026, UUID(int=0), None),
    (TOKEN, T, 2026, None, UUID(int=0)),
    (TOKEN, T, 2026),
    (TOKEN, T, 2026, C, M, "extra"),
])
def test_invalid_shape(args):
    assert not _valid_call_shape(
        STATEMENT, args, read_only=True,
    )


def test_write_executor_denied():
    assert not _valid_call_shape(
        STATEMENT,
        (TOKEN, T, 2026, C, M),
        read_only=False,
    )


def test_registered_only_for_authenticated_reads():
    from app.v23_sql_contract import PRODUCT_SQL
    assert STATEMENT in V23_READ_STATEMENTS_SUCCESSOR
    assert STATEMENT not in PRODUCT_SQL
