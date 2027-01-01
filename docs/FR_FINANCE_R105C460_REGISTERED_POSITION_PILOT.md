# R105C460 — registered receivable under consultation perimeter (source-only)

Base `7765f2739cb3f7c54af28665c8551eb30d1e9385`. R105C457 operator verified 282/282 Python sources on Oracle, API restarted, local and private-address TLS probes passed, production flags OFF. R105C459 external probes: health/auth status 200, unauthenticated auth/me and Pix capabilities 401, manual capabilities 200, registered position 503 with TLS verification 0. These observations do not attest authenticated financial reads or real payment operation.

The existing R105C431 authenticated GET route was absent from the R105C258 consultation perimeter. Add only the exact member-only registered-position path, its two existing obligation kinds, UUID and four-digit year to the GET allowlist. Session, tenant, cycle, loan, bearer and PostgreSQL projection verification remain in the existing handler; middleware admission is not an authorization. No POST, receipt write, payout, webhook, real provider or new SQL. Existing independently held R105C353 permit rules are unchanged.

Tests extend the existing pilot suite: both consultation/staging profiles, two valid kinds, invalid paths, non-GET methods, bad real flags, and no Pix/manual/payout/webhook admission without separate authorization. Existing R105C431 authenticated route and PG18 tests remain required. Require exact-SHA CI before source sync/deploy; rerun external anonymous probe expecting 401 after authorized deployment. Actual member read and provider/manual homologation remain separate.

Contract V2.3 §§1.7, 2.1/2.2 and 7.5; matrix 330/2310 unchanged. No real gate or acceptance promoted; PR #2 Draft and issue #5 open. No SQL, migrations, DB writes, deployment or APK Release in this source package.
