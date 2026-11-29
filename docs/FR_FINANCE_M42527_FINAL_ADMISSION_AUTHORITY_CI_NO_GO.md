# FR Finance M42527 — final admission authority fence in CI (NO-GO)

Base c5f8fca19e8cb71f6ed56fc72ce1d12faeb17a03; operator M40600/M40941/M40800 source-only verified; 154/154 workflows, general 7/7. V2.3 CM 2.9, 3.8, 6.1-A.2; CTM RET-19/20; CP26-0018, 0136, 0140, 0158–0160, 0251 historical applicability subject to decision. 330 IDs / 2310 stages unchanged. Issue #5 remains open.

M42526 validates admin session and paid license before admission, but row locks do not stop expiry while work is in flight. M42527 adds a final fence after the synthetic audit insert and before returning from the same transaction: canonical current actor, non-Master policy scope, paid license, exact document/policy, consumed but still unexpired two proofs, matching invite/consent/admission. Policy row is share-locked along with prior scope rows. No privileges or GUC changes. Failures roll back identity, consent, admission, obligations and audit. Existing register-only path remains a CI experiment and does not become real admission.

Regression in existing M41400/M41320 integration injects five real SQL evidence changes through a test-only connection proxy immediately after admission audit: admin revoke, session expiry, verification expiry, invitation expiry, entitlement expiry. Each must reach the late mutation, deny, and leave proof, identity, capacity, contribution and audit state unchanged; successful retry uses original evidence. This is a deterministic synthetic late-boundary simulation, not a claim of real concurrent revoke or key custody. Existing concurrency tests retained. The final application check is not a commit-time cryptographic guarantee; long caller-owned outer transactions and privileged owner remain outside the proof. No new policy for commercial capacity or acquired rights.

No new HTTP route, live activation, role, key service, schema, SQL catalog or migration. SQL045/046 still not applied; GUC/signing/custody, independent runtime authorization, global role recovery and provider proof remain NO-GO. No original DB access or restart.

PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF; PRODUCTION=BLOCKED.
