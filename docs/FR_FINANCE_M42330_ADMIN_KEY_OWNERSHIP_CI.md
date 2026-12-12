# M42330 — Admin key ownership and independent review, disposable CI only

Baseline 52dfb9863ac2ddb09f2a6955a15e06936e38fb49. CP26-0019, CP26-0061, CP26-0067, CP26-0074, CP26-0263, AT-47; issue #5; V2.3. No matrix acceptance promoted.

Existing M42320 shared helpers and M42290/M42300/M42310 fixture executors now validate primary, recovery, reviewer and prospective keys against current and historical ownership. A prospective key cannot belong to any recorded identity, including a retired key. A participating existing key cannot appear under another identity. Checks run after proof verification and inside the credential transaction, including at EXECUTE. Ordered transaction advisory locks serialize competing Admin claims at READ COMMITTED. No new table, database, role, service, migration, route or real account; existing M40700 CI test invocation remains unchanged.

25 additional tests: 15 cross-identity aliases in reset/rotation/recovery, four enrollment aliases, three rechecks after issue, two concurrent enrollment vs replacement races and one rollback/claim transfer. Existing tests and gates preserved. CI outcome pending publication.

Scope limitation: this is a cooperative fixture transaction protocol, not a database constraint or production key registry. Historical Master executors, onboarding, direct privileged fixture writes, actual identity proof, real independent human reviewers, pre-proof abuse and loss of both factors remain open. Advisory locks serialize only cooperating writers. Production key custody and SQL P0 require independent review. No real communication, payments or activation.
