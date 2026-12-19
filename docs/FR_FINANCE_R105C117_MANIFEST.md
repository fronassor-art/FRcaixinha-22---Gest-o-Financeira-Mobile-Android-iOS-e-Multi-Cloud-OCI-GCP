# FR Finance R105C117 — Manifesto integrado source-only

Status: `SOURCE_ONLY_CANDIDATE`
Base: `59745a241d0191dd3eb8980df79448db9d819bea`
Branch: `atualizacao-ai-studio-9b46a63187`
PR #2 permanece Draft; issue #5 permanece aberta.

## Arquivos do delta R105C117

| Arquivo | SHA-256 |
|---|---|
| `src/components/DashboardView.tsx` | `2b8a0b5195c7fbbfd2a385e3fc87edc703b9d6c18cfca09bc091f589fdee213e` |
| `backend/tests/m41320_product_pg18_ci.py` | `2f8bc8dc1d8912157556e380b4aca08bf2023912eb16224450d97a239479a8ed` |
| `backend/tests/test_r105c116_cleanup.py` | `eea5340f85d33561101417f60a59341087eef88f4a08415db7923d0a938cf355` |
| `docs/FR_FINANCE_R105C117_MANIFEST.md` | `nao_autorreferente` |

O Dashboard volta a derivar `member` exclusivamente de `state.currentRole`.
O painel Membro continua montando `ProductTransactionalPanelV23`; não há
fallback fictício nem acesso direto ao PostgreSQL. Administrador e Master
continuam usando as rotas autenticadas existentes.

## Componentes acumulados preservados

Os seguintes arquivos do R105C114–R105C116 permanecem no conjunto de revisão,
sem nova alteração nesta rodada:

- `backend/app/v23_read_boundary.py`
- `backend/app/v23_transaction.py`
- `backend/tests/test_r105c98_v23_read_boundary.py`
- `backend/tests/test_r105c98_v23_read_transaction.py`
- `backend/tests/test_r105c116_cleanup.py`

As integrações SQL V2.3, RLS/FORCE RLS, rotas existentes, simulação de
empréstimos e componentes Mercado Pago R105C62–R105C70 foram preservados.
Nenhuma migração, cobrança, Order, deploy ou alteração Oracle foi executada.

## Testes

- Suíte focalizada de fronteira, transação, route wiring e limpeza: **56 passed**.
- Suíte acumulada R105C114–R105C116: **116 passed** no último ciclo completo.
- `py_compile`: aprovado.
- `git diff --check`: aprovado.
- `npm run lint`: não executou o TypeScript por falta de
  `@typescript/typescript-android-arm64` no ambiente Node 24.22.1.
- PostgreSQL 18 descartável, CI remota e Android Release: ainda não executados
  neste checkpoint.

## Pendências de publicação e operação

1. Auditoria independente consolidada do pacote integrado.
2. Autorização de commit/push source-only.
3. CI PostgreSQL 18, frontend e Android Release no novo SHA.
4. Homologação física dos três perfis após CI aprovada.
5. Implantação Oracle somente com autorização operacional específica.

Flags: `PIX_REAL=OFF`, `PAGAMENTOS_REAIS=OFF`, `ATIVACAO_REAL=OFF`,
`PRODUCTION=BLOCKED`.
