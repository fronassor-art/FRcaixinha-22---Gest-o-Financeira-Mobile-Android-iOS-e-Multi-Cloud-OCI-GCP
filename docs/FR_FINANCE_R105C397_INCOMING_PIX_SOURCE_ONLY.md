# R105C397 — composição de Pix de entrada, source-only

Base `0ba37f3b8b1029b8cfbc48f1cd15563c8d31e385`. PR #2 Draft, issue #5 aberta.
R105C396: operador atestou identidade Mercado Pago da caixinha oficial, arquivo
criptografado vinculado ao FastAPI, autorização temporária revogada, 272/272
arquivos de fonte Oracle íntegros, PostgreSQL preservado. Isso não atesta
capacidade comercial de cobrança, OAuth vigente, webhook, extrato ou ledger.

## Entregas e rastreabilidade

Reutiliza Caderno/Contrato Mestre V2.3 §§ 7.5, 8.6, 9.8 e 16.3; frentes 10, 11,
13, 14, 15, 20 da matriz M39100–M39429. Preserva os 330 IDs, as 2310 etapas,
AT-11/AT-28 e estados históricos. Não promove evidência externa nem aceite.

| Requisito / módulo existente | Delta R105C397 / prova |
|---|---|
| M4100 Orders Pix | `mp_orders_api.py`: conta **e ambiente** concordantes |
| M4600 reserva antes de POST | `mp_orders_workflow.py`: validar checkout também em replay e antes de GET |
| M3400/M4100/M4400/M5100/M5200/M6000 | `r105c397_incoming_pix.py`: escopo membro/ciclo/obrigação, binding segregado, journal, MockTransport, evento assinado, inbox, GET, extrato e plano balanceado |
| M3800 + V2.3 mobile | Cotação da contribuição com cycle_id, autorização e valor; QR local a partir do copia-e-cola do PSP; aceitar campos opcionais null; ocultar QR após recibo; escopo da sessão nas telas contribuição/parcela; respeitar capabilities também em empréstimos |
| Contrato 8.6 | Reutiliza imputação juros/mora/multa/principal e valida vínculo e componentes da parcela |
| AT-11/AT-28 | `backend/tests/test_r105c397_incoming_pix.py`: concorrência, POST incerto, repetição 10 vezes, evento fora de ordem, HMAC/conta/tenant, divergência GET/extrato, contribuição/parcela, modo real bloqueado |
| Android | `src/tests/r105c397_pix_boundary.test.ts`: normalização, escopo da cotação, rejeições e recibo; CI geral lint/build/APK debug ainda obrigatório |

Candidate is intentionally not mounted in FastAPI, requires CI isolated flags,
explicit PRODUCTION=BLOCKED, exact httpx.MockTransport and uses only a constant
non-secret synthetic token. No real credential read, live webhook, provider
network, SQL, atomic posting, payable synthetic QR or receipt generation.
A signed webhook is a wake-up hint; the authenticated GET determines state.
Replaying it may re-read sources; no financial effect is applied. The
synthetic test journal is concurrency-safe only within a test process, NOT
a persistent journal or proof of PostgreSQL durability.

## Cutover plan — do not execute yet

1. Confirm commercial PSP authorization for tenant Pix IN, separate from
   license and Money Out; existing identity probe is not payment permission.
2. Select active authorized official cycle/adhesion and actual obligation
   (member and cycle scoped). No fictional data in official caixinha. Establish
   persistent server-held account binding, OAuth consent, revocation/version
   and credential custody; no member-supplied account, amount, or attempt.
3. Review catalog of the **existing** authoritative database, journal/inbox
   constraints, reservation, idempotency, immutable external references,
   session/tenant/role admission and atomic ledger/receipt update. Existing
   M5100 adapter is staging-only and atomic_post_once refuses all posting;
   never redirect its DSN or create a parallel authoritative database.
   The source-only plan is not a database mutation permit. Review compatible
   SQL only in disposable PG18, verify backup/restore and inverse, separately
   authorize any actual SQL change. Enforce oldest matured loan obligation,
   legally approved charges, valid cycle/contract and server-side balance
   within the transaction; member UI quote is not the financial authority.
4. New narrowly reviewed private egress for exact Orders create/read endpoints;
   current Caddy identity GET only, M40740 and M40840 remain hard NO-GO.
   Review idempotency/recovery, TLS, fixed host/method/path and credential
   redaction; do not use the identity socket as a general HTTP proxy.
5. Configure signed webhook ingress in existing Caddy/API only after custody
   of the provider webhook secret and durable account-scoped inbox. No
   signatures or authentic statements fabricated. Obtain independent verified
   statement source and verify actual PSP payment states/QR semantics.
6. Demonstrate disposable/isolated integration: retries, concurrent
   manual/PSP receipts, stale or divergent provider IDs, restore/commit
   uncertainty, settlement/refund and single economic effect. Replace
   existing runtime/SQL NO-GO only after reviewed enforcement, owner signoff
   and applicable external legal/commercial proof (issue #5). Do not enable
   flags merely because the CI passes.
7. Controlled deployment with backup/rollback and explicit authority. Then
   one separately authorized receiving operation, authentic payment,
   independently reconciled journal and receipt; no payout in this scope.
8. Build and verify commercial Release APK signed with the existing key,
   versionCode higher than 4000403, validate Android roles and actual QR,
   upgrade without loss and only then publish to authorized participants.
   Current public 4000403 is unchanged.

No modifications to provider identity setup, OCI IAM/firewall, SQL/migrations,
official tenant, commercial license, keys, current Caddy or application
servers. PIX_REAL/PAGAMENTOS_REAIS/ATIVACAO_REAL OFF, production BLOCKED.
