#!/usr/bin/env python3
"""Real PG18 restore proof; disposable networkless CI container only."""
import os
from pathlib import Path
import subprocess
import tempfile
import frfinance_m18_15_f3b4_r63_fresh_compose as r
assert os.environ.get("GITHUB_ACTIONS")=="true" and os.geteuid()!=0
assert subprocess.check_output(["postgres","--version"]).startswith(b"postgres (PostgreSQL) 18.")
with tempfile.TemporaryDirectory(prefix="r63-ci-",dir="/tmp") as d:
    root=Path(d);pg=root/"pg";sock=root/"sock";sock.mkdir()
    subprocess.run(["initdb","-D",str(pg),"--auth=trust","--no-locale","-E","UTF8"],check=True,stdout=subprocess.DEVNULL)
    subprocess.run(["pg_ctl","-D",str(pg),"-l",str(root/"pg.log"),
        "-o","-c listen_addresses='' -k "+str(sock)+" -p 5433","-w","start"],check=True,stdout=subprocess.DEVNULL)
    try:
        # Reuse the disposable cluster's existing database under the R19
        # CI identity. No external database or operational roles.
        subprocess.run(["psql","-X","-h",str(sock),"-p","5433","-d","template1",
            "-v","ON_ERROR_STOP=1","-c","ALTER DATABASE postgres RENAME TO frfinance_f2b_ci"],
            check=True,stdout=subprocess.DEVNULL)
        conn=["-h",str(sock),"-p","5433","-d","frfinance_f2b_ci"]
        psql=["psql","-X","-qAt","-v","ON_ERROR_STOP=1",*conn]
        def sql(v):return subprocess.check_output(psql,input=v.encode())
        def dump(tz="UTC"):
            return subprocess.check_output(["pg_dump",*conn,"-Fc"],
                env={**os.environ,"PGOPTIONS":"-c TimeZone="+tz})
        def report():return r.b.parse(sql(r.b.capture_sql("ci")))
        def metadata():
            return r.typed.meta.parse(sql(r.typed.meta.sql("ci")))[1]
        def typed_query(payload):return subprocess.check_output(psql,input=payload)
        def guard():
            assert os.environ.get("GITHUB_ACTIONS")=="true"
            assert sql("SELECT current_database()='frfinance_f2b_ci' AND inet_server_addr() IS NULL;")==b"t\n"
        def extract(raw):return r.data.extract(["pg_restore"],raw)
        sql("""CREATE ROLE frc_ai_app LOGIN;
        CREATE ROLE frc_ai_auth LOGIN;
        CREATE ROLE frc_ai_verifier LOGIN;
        CREATE TABLE public.stable(id integer PRIMARY KEY, stamp timestamptz NOT NULL, label text);
        INSERT INTO public.stable VALUES(1,'2026-12-06 10:00:00+00','10:00:00+00'),
            (2,'2026-12-06 10:00:00+00',NULL);
        CREATE TABLE public.sessions(id integer PRIMARY KEY, parent integer REFERENCES public.stable(id), value text);
        INSERT INTO public.sessions VALUES(1,1,'old');
        ALTER TABLE public.sessions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.sessions FORCE ROW LEVEL SECURITY;
        CREATE POLICY deny_sessions ON public.sessions USING(false);
        CREATE SEQUENCE public.stable_id_seq;
        SELECT setval('public.stable_id_seq',9,true);""")
        protected=dump();p=report();meta=metadata()
        sql("""UPDATE public.sessions SET value='new' WHERE id=1;
        INSERT INTO public.sessions VALUES(2,1,E'\\\\.\\n\\t');
        ALTER TABLE public.sessions NO FORCE ROW LEVEL SECURITY;
        DROP POLICY deny_sessions ON public.sessions;""")
        fresh=dump("America/Belem");z=report()
        old,oseq=extract(protected);new,nseq=extract(fresh)
        from collections import Counter
        changed=frozenset({"sessions"})
        assert p["data"]["stable"]==z["data"]["stable"]
        assert Counter(old["stable"][1])!=Counter(new["stable"][1])
        template=subprocess.check_output(["pg_restore","--clean","--if-exists","--file=-"],input=protected)
        try:r.compose(template,old,oseq,new,nseq,changed)
        except r.b.Blocked as exc:assert str(exc)=="R63_UNCHANGED_COPY"
        else:raise AssertionError("R63 regression fixture did not reproduce original failure")
        verified=r.verified_copy_tables(old,oseq,new,nseq,changed,p,z,meta,typed_query,guard,oracle=False)
        assert verified["stable"]==old["stable"] and verified["sessions"]==new["sessions"]
        # All temp-table proof transactions roll back, including failed proof.
        assert report()==z
        for label,table,column,value in (("INSTANT","stable",1,b"2026-12-06 07:00:01-03"),
                ("TEXT","stable",2,b"07:00:00-03"),("NULL","stable",2,b""),
                ("CHANGED","sessions",2,b"forged")):
            rows=list(new[table][1]);idx=next(i for i,row in enumerate(rows)
                if (label!="NULL" or row[column] is None) and (label!="TEXT" or row[column] is not None))
            row=list(rows[idx]);row[column]=value;rows[idx]=tuple(row)
            bad={**new,table:(new[table][0],rows)}
            try:r.verified_copy_tables(old,oseq,bad,nseq,changed,p,z,meta,typed_query,guard,oracle=False)
            except r.b.Blocked as exc:assert str(exc)=="R19_ROW_FINGERPRINT_MISMATCH"
            else:raise AssertionError("R63 typed proof accepted "+label)
            assert report()==z
        # Forged protected archive is also rejected, not just fresh.
        cols,rows=old["stable"];bad_old={**old,"stable":(cols,[(rows[0][0],rows[0][1],b"forged"),*rows[1:]])}
        try:r.verified_copy_tables(bad_old,oseq,new,nseq,changed,p,z,meta,typed_query,guard,oracle=False)
        except r.b.Blocked as exc:assert str(exc)=="R19_ROW_FINGERPRINT_MISMATCH"
        else:raise AssertionError("R63 accepted forged protected archive")
        assert report()==z
        print("R63_CI_TYPED_COPY_EQUIVALENCE_AND_TAMPER_REJECTION=PASS")
        script=r.compose(template,old,oseq,verified,nseq,changed)
        subprocess.run([*psql,"--single-transaction","--file=-"],input=script,check=True,stdout=subprocess.DEVNULL)
        assert sql("SELECT count(*) FROM public.sessions WHERE value='new';")==b"1\n"
        assert sql("SELECT count(*) FROM public.sessions;")==b"2\n"
        assert sql("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid='public.sessions'::regclass;")==b"t\n"
        assert sql("SELECT count(*) FROM pg_policies WHERE tablename='sessions' AND policyname='deny_sessions';")==b"1\n"
        assert sql("SELECT last_value FROM public.stable_id_seq;")==b"9\n"
        assert sql("SELECT count(*) FROM pg_constraint WHERE conrelid='public.sessions'::regclass AND contype='f';")==b"1\n"
        actual,aseq=extract(dump())
        assert aseq==nseq and all(actual[n][0]==verified[n][0] and Counter(actual[n][1])==Counter(verified[n][1]) for n in verified)
        assert report()["data"]==z["data"] and report()["catalog"]==p["catalog"] and report()["context"]==p["context"]
        print("R63_CI_PROTECTED_SCHEMA_CURRENT_DATA_RESTORE=PASS")
        # A foreign key violation in a changed COPY block must roll back
        # the entire schema/data script, not leave partially restored rows.
        bad={**verified,"sessions":(verified["sessions"][0],[(b"3",b"999",b"bad")])}
        invalid=r.compose(template,old,oseq,bad,nseq,frozenset({"sessions"}))
        result=subprocess.run([*psql,"--single-transaction","--file=-"],input=invalid,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        assert result.returncode!=0
        after,seq=extract(dump())
        assert seq==aseq and all(after[n][0]==actual[n][0] and Counter(after[n][1])==Counter(actual[n][1]) for n in actual)
        print("R63_CI_INVALID_FK_ATOMIC_ROLLBACK=PASS")
    finally:subprocess.run(["pg_ctl","-D",str(pg),"-m","immediate","-w","stop"],check=True,stdout=subprocess.DEVNULL)
