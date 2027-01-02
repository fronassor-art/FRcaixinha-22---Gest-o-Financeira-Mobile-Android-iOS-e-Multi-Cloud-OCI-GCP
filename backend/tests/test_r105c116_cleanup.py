import asyncio

from backend.tests.m41320_product_pg18_ci import (
    _compose_cleanup_failure,
    _run_cleanup_step,
    _run_reapply_if_restored,
)


def test_primary_failure_without_rollback_failure_is_preserved():
    failures = []
    primary = ValueError("primary diagnosis")
    assert asyncio.run(_run_cleanup_step("rollback", lambda: None, failures))
    composed = _compose_cleanup_failure(primary, failures)
    assert composed is None
    assert str(primary) == "primary diagnosis"


def test_primary_failure_with_rollback_failure_keeps_both():
    failures = []

    async def broken():
        raise RuntimeError("rollback failed")

    assert not asyncio.run(_run_cleanup_step("rollback", broken, failures))
    composed = _compose_cleanup_failure(ValueError("primary failed"), failures)
    assert isinstance(composed, ExceptionGroup)
    assert "primary failed" in str(composed.exceptions[0])
    assert "rollback failed" in str(composed.exceptions[1])


def test_independent_cleanup_failures_are_recorded_separately():
    failures = []

    async def first():
        raise OSError("cleanup one")

    async def second():
        raise LookupError("cleanup two")

    assert not asyncio.run(_run_cleanup_step("cleanup_one", first, failures))
    assert not asyncio.run(_run_cleanup_step("cleanup_two", second, failures))
    assert [name for name, _ in failures] == ["cleanup_one", "cleanup_two"]


def test_original_diagnosis_is_not_replaced_by_cleanup_failure():
    failures = []
    primary = AssertionError("M42800_ADMISSION_SQL_DENIED")

    async def broken():
        raise RuntimeError("ACL readback failed")

    asyncio.run(_run_cleanup_step("rollback_readback", broken, failures))
    composed = _compose_cleanup_failure(primary, failures)
    rendered = " ".join(str(item) for item in composed.exceptions)
    assert "M42800_ADMISSION_SQL_DENIED" in rendered
    assert "ACL readback failed" in rendered


def test_reapply_is_blocked_without_proven_restoration():
    failures = []
    called = False

    async def reapply():
        nonlocal called
        called = True

    assert not asyncio.run(_run_reapply_if_restored(False, reapply, failures))
    assert called is False
    assert failures == [("reapply_skipped", "RESTORATION_NOT_PROVEN")]
