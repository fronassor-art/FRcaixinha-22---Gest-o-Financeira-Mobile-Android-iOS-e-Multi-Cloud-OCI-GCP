# M42300 — Admin recovery enrollment and persistent recovery budget (CI only)

Baseline 68424619a0fc2495fce3b1bbef5620f1936f2de9. Caderno/Contrato V2.3, RoleGrant, PASSWORD_RECOVERY CP26-0263, AT-47, issue #5. No matrix acceptance promotion.
- Initial recovery key enrollment for existing Admin primary possession key, with active scoped grant, explicit session-to-grant binding, bearer, password, new recovery proof and independent-review proof. Atomic history, audit and session revocation. No privilege grants.
- Identity-wide attempt budget shared across Admin grants and issue/execute phases; proof of possession required before charging; committed separately from M42290 transaction. Four attempts per 60 seconds are laboratory parameters, not approved production policy. M42290 rechecks context and proofs; reset renews recovery key and revokes prior sessions.
- Tests use existing M40700 PG18 and m42240 fixtures, including scope, invalid factors, revocation, concurrent enrollment, rollback, budget concurrency, cross-grant and expiry window.
- Limitations: fixture creates primary key, grant, reviewer and session binding; no production adapter, real initial primary enrollment, independent custody, pre-proof rate limit, enrollment rate limit or primary-key replacement. M42290 direct internal executor remains test-only and does not enforce the new wrapper; no claim of hardened boundary. No combined Master/Admin recovery policy. No API, migration, real session issuance, external messages or service changes.
- PIX_REAL/PAGAMENTOS_REAIS/ATIVACAO_REAL OFF; PRODUCTION BLOCKED.
