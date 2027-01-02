# FR Finance - R105C157 source-only checkpoint

Baseline: 7303923f8b6365c0c921ef9412e811e457486012
Branch: atualizacao-ai-studio-9b46a63187
PR #2: Draft. Issue #5: open.

## Scope

This source-only package prepares the V2.3 authenticated read actor successor for Oracle and wires apply, inverse, and reapply into the existing disposable PostgreSQL 18 CI job. The SQL changes only fr_v23_actor(text,uuid,boolean). They do not create schema objects, modify table data, grant or revoke privileges, transfer ownership, or enable financial writes.

The read branch avoids row locks only when the SQL transaction is already READ ONLY. The write branch keeps FOR SHARE OF s,u,t,m. Both candidates require exact DB, role, server version, port, local socket/loopback, catalog digest, owner, SECURITY DEFINER, search_path, effective ACL and postcondition checks. Raw proacl, owner, config and definer status must remain identical. The operational profile requires the existing frc_ai_owner session to assume frc_ai_v23_owner. The migration creates no role membership.

## R105C159 successor attestation correction

The audited successor digest is the SHA-256 of PostgreSQL `pg_get_functiondef()` output: `a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61`. Both source and operational successor pins use this exact value. The predecessor/baseline actor remains independently pinned to `f714bbf0a96e356162c49d11c35da847ed62015c402263548b0724160d60fc8c`; the rollback artifact is unchanged. The SHA-256 of the raw function DDL excerpt in the migration is a different measurement (`ac8e10b54224f89ea45f7caa6bad36117b421756249da0600a433a56cbada721`) and is not used as an attestation pin. The previous incorrect successor value `d6269f4732fce1b70857fbef299070f7650e537da35d3dd182892e45812b9695` is not accepted.

R105C159 leaves owner, ACL, PUBLIC, SECURITY DEFINER, search_path, RLS/FORCE RLS and transaction lock checks unchanged. Unit tests verify the literal pins, preserve the predecessor pin, distinguish raw DDL from `pg_get_functiondef()`, and reject altered bodies, owner/profile crossover and permission drift without monkeypatching either successor constant. Acceptance of the exact applied successor is exercised by M42800 against PostgreSQL 18; that new-SHA workflow result is recorded separately after publication and must not be inferred from local tests.


## Files and SHA-256

| File | SHA-256 |
|---|---|
| .github/workflows/validacao-atualizacao.yml | 20c71956bc0070f19687a3e01f1e4c1c68857b4cebc6bef765026845d3d4d860 |
| backend/app/v23_read_boundary.py | 474bc61d98ee34b644ef263c71460b951c61a1ec6d30b2433de3ef7d024de5d9 |
| backend/scripts/frfinance_m42540_release_schema_plan.py | 447f7c7beeb09e73e7ed15c8c4f4f44b32f74310313bae3e07d002d9c2f32013 |
| backend/tests/sql/r105c129_v23_readonly_ci_only.sql | d3555ef8de18a500e373911808a53b8f3f5fe38b020c3da75be7d16bee563d3f |
| backend/tests/test_r105c98_v23_read_boundary.py | fd664edfac617fa72b95022f82f2df9012f477242deb04d96aa2920059289ae9 |
| backend/tests/test_r105c129_readonly_sql.py | 8a75600e4c2e10e086bda08f809edfb770c4d3dbfbb61c2cdd6b41b5f1e6088d |
| backend/migrations/candidates/r105c157_v23_readonly_auth_operational.sql | 4415aa3adbe56761fb060af5adb3d2320a7d24b4c3298da7474a66e1786e919e |
| backend/migrations/candidates/r105c157_v23_readonly_auth_rollback.sql | 5c649bc71d9f91a3b0692ad1236c47be22de5225eceba9e4f9a29fdd4c00aab5 |

This manifest intentionally does not contain its own hash.

## Validation actually run

- R105C159 focused read-boundary plus read-only SQL regressions: 51 passed locally. The unit suite does not substitute for PostgreSQL 18 M42800/M42915 workflows.
- Python compilation: PASS for modified Python modules/tests.
- git diff --check: PASS.
- R105C158 Push 50986068719 and PR 50986082449 completed candidate apply, rollback and reapply, then failed with V23_READ_CATALOG_INVALID because the successor pins were d6269f... while audited pg_get_functiondef() digest is a2e1b0... . R105C159 corrects only the two successor pins; new-SHA PG18 re-execution is pending.
- R105C157 CI identity correction: the disposable PostgreSQL service was observed at exact server address 172.18.0.2; candidate CI gates this address only. The Oracle profile remains restricted to local socket/loopback and port 5433.
- Workflow YAML parser: not run; PyYAML is absent. Workflow changes were reviewed but not parser-validated.
- Oracle reads, SQL, ACL updates, deployment, restart, backup/restore: not run.

## Operational status

The Oracle facts here are the operator-provided R105C156.1 evidence, not fresh queries from this session. OCI CLI is inside Debian PRoot and this Codex process is itself inside PRoot; nested proot-distro login cannot be used here. No remote command was issued.

R105C102 legacy ACL revocation remains pending. This package does not claim all active consumers have migrated. backend/app/v23_transaction.py still returns HTTP 503 unconditionally for writes. Manual record, review, settlement, ledger update and receipt flows therefore are not ready to enable. M41180, M40840 and financial flags remain in force.

The public checkpoint-route 404 is not explained by main.py matching on disk. Running FastAPI process imports and Caddy routing were not attested. The next read-only check must compare systemd MainPID, ExecStart and WorkingDirectory; that PID's cmdline/cwd; hashes of imported files; API routes on loopback; and the same paths through public HTTPS. No restart is part of that check.

## Cut and rollback outline (not authorization to execute)

1. Obtain an encrypted backup and prove restoration in an authorized disposable target; this evidence is still absent.
2. Re-attest the DB, PG18, predecessor function digest f714bbf0a96e356162c49d11c35da847ed62015c402263548b0724160d60fc8c, ACL, owner, config and existing role assumption.
3. Apply the guarded actor candidate, then rerun full V2.3 catalog attestation and the 15 authorized reads.
4. Deploy the separately CI-approved backend SHA. Verify active process hashes, private sockets, HTTPS route set and no-store responses.
5. Keep financial writes blocked until the runtime release contract, consumer cutover, isolation tests and manual register/review reconciliation are accepted.
6. Roll back the actor only when the inverse candidate confirms the exact successor digest and metadata. Restore backend code separately to the previous immutable release. Neither operation is authorized here.

Decision: SOURCE_PACKAGE_PREPARED. Not PG18-homologated, Oracle-applied, deployed, or GO for manual writes. Next step is owner approval to publish this exact package to the existing branch so CI can run apply/inverse/reapply on PG18. Backup, Oracle migration, backend deployment, release-gate change and financial activation each need separate specific authorization. PIX_REAL=OFF, PAGAMENTOS_REAIS=OFF, ATIVACAO_REAL=OFF, PRODUCTION=BLOCKED.
