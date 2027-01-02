# R105C474 — Institutional/commercial exclusion and Oracle catalogue binding (NO-GO)

2027-01-01 · Belém. Predecessor R105C471 `8f16643ac3faac017ae3c066b2c01fd053d772da`, operator-confirmed R105C472 source-only and CI 175/175 (general push 53176768336, PR 53176775108). R105C473 operator output: identity VM/DB and deployed marker R105C463 PASS, SSH restored preserving other rules, read-only transaction rolled back, psql/SSH exit 0; no DB writes, migrations or service restart. Evidence is operator-reported, not a new remote execution here.

## Real versus disposable boundary

- Oracle canonical `fr_v23_license(uuid,uuid)`: body SHA256 `4f952064be0652293dda0fd08e7b52ff4103831bf217b68e3b1ebbdb3c6f9bc7`, definition SHA256 `5900920d154a803d21e9d6d10efc797c757af32dc366984339886969410220ea`, owner `frc_ai_v23_owner`, NOLOGIN/NOSUPERUSER/NOINHERIT/NOBYPASSRLS/NOCREATEROLE, SECURITY DEFINER, search_path pg_catalog, pg_temp, owner-only EXECUTE, nonlive predicate retained. The seven textual callers (accept_policy, admin_draft_activation, admit_internal, cycle, expense_event, invite, reserve_event) are not a complete dependency proof.
- Institutional CI relations absent. Plans Essencial 20/40 and Intermediario 50/50 active; Ampliado blocked. The real definer has no captured SELECT columns on platform_license_plans or saas_license_entitlements, and users.is_master is absent from its captured SELECT column list. Do not copy CI ACLs or weaken FORCE RLS; the production-compatible narrow read/locking policy and reverse manifest must be designed explicitly.
- R105C468 V2.3 decision allows institutional use only for the single official tenant and explicitly reserves actual capacity, validity and concession to the proprietor. No assumption of approval from a generic continuation request; no commercial payment, receipt, contract acceptance or audit evidence manufactured.

## Source-only advancement

`backend/tests/m41320_product_pg18_ci.py`: canonical CI branch now tests the whole interval overlap predicate for active commercial terms [start,end), not merely an unexpired commercial term. The existing real-schema CI payment/preparation/entitlement fixture produces an overlapping commercial right for the synthetic official tenant inside a savepoint; authorization must deny for the business reason, then rollback restores institutional-only authorization and zero commercial rows for that tenant. Existing commercial tenant and revocation cases remain.

New disposable shared-row exclusion proof demonstrates atomic mutually exclusive range assignment, with observed blocking in both grant-first and commercial-first orders, CHECK violation on overlap, allowed adjacent periods, repeated institutional assignment denied, stale REPEATABLE READ serialization denial, and release of the fence when the first transaction rolls back. Runtime and migration trees untouched. No real SQL execution. Marker `R105C474_CROSS_DOMAIN_OVERLAP_LOCK_CI=PASS` must be observed in CI before claiming the test passed.

The shared-row test is an implementation primitive, not a migration or operational issuance service. It represents one interval per domain for test purposes; a release must handle multiple historical/future commercial intervals and all issuance, renewal, status change, revocation and upgrade entrypoints. The live shared authority must be transactionally coupled to those writes; a reader-only NOT EXISTS or advisory lock alone cannot prove stale-snapshot exclusion. Preserve the revocation fence and commercial verification body.

## Remaining release conditions and traceability

CTM 3.1-A.2, 3.6–3.9, 4.2 and R105C468; AT-03/04, tenant segregation and financial gates remain open. No changes to the 330 IDs or 2310 steps or to signoff states. Required: owner decision for plan/explicit interval, actual official tenant and active Master/Admin binding; exact candidate/rollback against collected function and relation hashes, least-privilege operational authority, real catalogue-negative and whole-transaction race tests, restoration-tested backup and specific approval before applying; separate actual concession; legitimate member terms and cycle; Pix and manual receipts jointly with independent reconciliation and anti-duplication gates. Existing commercial path must not be disabled for unrelated tenants.

Flags remain PIX_REAL=OFF, PAGAMENTOS_REAIS=OFF, ATIVACAO_REAL=OFF, PRODUCTION=BLOCKED. PR #2 Draft; no merge, deployment, actual concession, SQL mutation, cycle creation, provider request or APK distribution. Source sync requires exact SHA CI approval.
