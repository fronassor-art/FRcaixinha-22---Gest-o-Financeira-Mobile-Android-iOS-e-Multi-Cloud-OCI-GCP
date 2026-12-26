import pytest

from app.v23_read_boundary import (
    R105C215_REQUIRED_COLUMNS,
    verify_r105c215_columns,
    V23ReadAttestationError,
)


def rows():
    return [
        dict(
            relation_name=relation,
            column_name=column,
            owner_select=True,
            app_select=False,
        )
        for relation, columns in R105C215_REQUIRED_COLUMNS.items()
        for column in columns
    ]


def test_complete_projection_columns():
    verify_r105c215_columns(rows())


@pytest.mark.parametrize("relation,column", [
    ("cycles", "year"),
    ("loans", "disbursed_at"),
    ("loan_installments", "paid_interest"),
    ("contributions", "amount_due"),
    ("sessions", "token_hash"),
    ("memberships", "user_id"),
    ("fr_v23_admission", "membership_id"),
])
def test_missing_required_column(relation, column):
    data = [
        row for row in rows()
        if (row["relation_name"], row["column_name"])
        != (relation, column)
    ]
    with pytest.raises(V23ReadAttestationError):
        verify_r105c215_columns(data)


@pytest.mark.parametrize("key,value", [
    ("owner_select", False),
    ("owner_select", None),
    ("app_select", True),
    ("app_select", None),
])
def test_invalid_privilege(key, value):
    data = rows()
    data[0][key] = value
    with pytest.raises(V23ReadAttestationError):
        verify_r105c215_columns(data)


def test_duplicate_column():
    data = rows()
    data.append(dict(data[0]))
    with pytest.raises(V23ReadAttestationError):
        verify_r105c215_columns(data)


def test_extra_column_app_select_denied():
    data = rows()
    data.append({
        "relation_name": "contributions",
        "column_name": "additional_private_column",
        "owner_select": False,
        "app_select": True,
    })
    with pytest.raises(V23ReadAttestationError):
        verify_r105c215_columns(data)
