"""FR Finance M40580: fail-closed static SQL boundary scanner.

Works on AST only. No imports of application code, no DB, no SQL execution.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SENSITIVE_PATHS = (
    "backend/app/database.py",
    "backend/app/dependencies.py",
    "backend/app/routers/saas_promotions.py",
    "backend/app/routers/loans.py",
    "backend/app/routers/contributions.py",
    "backend/app/v23_quota_read.py",
    "backend/app/v23_contribution_read.py",
)
SQL_METHODS = frozenset(("execute", "fetch", "fetchrow", "fetchval", "executemany"))


def is_literal_sql(node: ast.AST, constants=frozenset()) -> bool:
    """Accept literals and names bound only to module-level literal SQL constants."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if isinstance(node, ast.Name):
        return node.id in constants
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return is_literal_sql(node.left, constants) and is_literal_sql(node.right, constants)
    return False


def audit_source(path: Path) -> tuple[int, list[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    checked = 0
    constants=set()
    for statement in tree.body:
        if (isinstance(statement, ast.Assign) and len(statement.targets)==1
                and isinstance(statement.targets[0], ast.Name)
                and statement.targets[0].id.isupper()
                and is_literal_sql(statement.value)):
            constants.add(statement.targets[0].id)
    problems = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in SQL_METHODS:
            continue
        # Examine all receivers, not just variables named "conn". This
        # catches a future refactor from conn.fetch(...) to db.fetch(...).
        checked += 1
        if not node.args or not is_literal_sql(node.args[0], constants):
            problems.append(f"{path.name}:{node.lineno}:DYNAMIC_SQL_ARGUMENT")
    return checked, problems


def source_report() -> dict[str, tuple[int, list[str]]]:
    return {path: audit_source(ROOT / path) for path in SENSITIVE_PATHS}


def main() -> int:
    r = source_report()
    for path, (count, issues) in r.items():
        print(f"M40580_{Path(path).stem.upper()}_SQL_CALLS={count}")
        if issues:
            for issue in issues:
                print("M40580_DYNAMIC_SQL_BLOCKED=" + issue)
    counts = [r[k][0] for k in SENSITIVE_PATHS]
    safe = all(count > 0 and not r[path][1] for path, count in zip(SENSITIVE_PATHS, counts))
    print("M40580_STATUS=" + ("PASS_STATIC_LITERAL_SQL_ONLY" if safe else "BLOCKED_DYNAMIC_SQL"))
    print("M40580_SCOPE=SEVEN_CRITICAL_AND_V23_PROJECTION_FILES_NOT_WHOLE_REPOSITORY")
    print("M40580_SQL_EXECUTION=NONE")
    print("M40580_ORIGINAL_DB=NOT_ACCESSED")
    print("M40580_GUC_SPOOF_EXPOSURE=NOT_REMEDIATED")
    print("M40580_PRODUCTION=BLOCKED")
    return 0 if safe else 2


if __name__=="__main__":
    raise SystemExit(main())