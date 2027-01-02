"""Source-only SQL consumer inventory for the R105C102 ACL decision."""
from __future__ import annotations

import ast
import re
from pathlib import Path


RELATIONS = frozenset({
    "contract_acceptances", "contract_documents", "contributions",
    "member_lifecycle_requests", "cycles", "loans", "memberships", "tenants",
    "ledger_accounts", "ledger_entries", "ledger_transactions", "users",
})
REFERENCE = re.compile(
    r"\b(?:FROM|JOIN|UPDATE|INTO|DELETE\s+FROM)\s+(?:ONLY\s+)?"
    r"(?:(?:public)\.)?([a-z_][a-z_0-9]*)\b", re.I,
)
WRITE = re.compile(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO)\b", re.I)


def inventory(root: Path) -> dict[str, dict[str, set[str]]]:
    result: dict[str, dict[str, set[str]]] = {}
    for path in sorted((root / "backend" / "app").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or type(node.value) is not str:
                continue
            matches = {name.lower() for name in REFERENCE.findall(node.value)}
            matches &= RELATIONS
            if not matches:
                continue
            mode = "write" if WRITE.search(node.value) else "read"
            key = path.relative_to(root).as_posix()
            module = result.setdefault(key, {})
            for name in matches:
                module.setdefault(name, set()).add(mode)
    return result


def render(root: Path) -> str:
    rows = inventory(root)
    lines = [
        "# R105C102 — consumidores SQL por análise estática",
        "",
        "Escopo: literais SQL em backend/app. Referências geradas "
        "dinamicamente exigem revisão manual. write inclui qualquer literal "
        "com DML. Esta lista não comprova autorização em runtime.",
        "",
        "| Módulo | Relações e acesso |",
        "|---|---|",
    ]
    for module, relations in sorted(rows.items()):
        detail = ", ".join(
            f"{relation} ({'/'.join(sorted(modes))})"
            for relation, modes in sorted(relations.items())
        )
        lines.append(f"| {module} | {detail} |")
    lines += ["", f"Módulos com referências: {len(rows)}.", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    print(render(Path(__file__).resolve().parents[2]), end="")
