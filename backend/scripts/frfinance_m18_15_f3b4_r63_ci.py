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
        conn=["-h",str(sock),"-p","5433","-d","postgres"]
        psql=["psql","-X","-qAt","-v","ON_ERROR_STOP=1",*conn]
        def sql(v):return subprocess.check_output(psql,input=v.encode())
        def dump():return subprocess.check_output(["pg_dump",*conn,"-Fc"])
        def extract(raw):return r.data.extract(["pg_restore"],raw)
        sql("""CREATE TABLE public.stable(id integer PRIMARY KEY);
        INSERT INTO public.stable VALUES(1);
        CREATE TABLE public.sessions(id integer PRIMARY KEY, parent integer REFERENCES public.stable(id), value text);
        INSERT INTO public.sessions VALUES(1,1,'old');
        ALTER TABLE public.sessions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.sessions FORCE ROW LEVEL SECURITY;
        CREATE POLICY deny_sessions ON public.sessions USING(false);
        CREATE SEQUENCE public.stable_id_seq;
        SELECT setval('public.stable_id_seq',9,true);""")
        protected=dump()
        sql("""UPDATE public.sessions SET value='new' WHERE id=1;
        INSERT INTO public.sessions VALUES(2,1,E'\\\\.\\n\\t');
        ALTER TABLE public.sessions NO FORCE ROW LEVEL SECURITY;
        DROP POLICY deny_sessions ON public.sessions;""")
        fresh=dump()
        old,oseq=extract(protected);new,nseq=extract(fresh)
        template=subprocess.check_output(["pg_restore","--clean","--if-exists","--file=-"],input=protected)
        script=r.compose(template,old,oseq,new,nseq,frozenset({"sessions"}))
        subprocess.run([*psql,"--single-transaction","--file=-"],input=script,check=True,stdout=subprocess.DEVNULL)
        assert sql("SELECT count(*) FROM public.sessions WHERE value='new';")==b"1\n"
        assert sql("SELECT count(*) FROM public.sessions;")==b"2\n"
        assert sql("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid='public.sessions'::regclass;")==b"t\n"
        assert sql("SELECT count(*) FROM pg_policies WHERE tablename='sessions' AND policyname='deny_sessions';")==b"1\n"
        assert sql("SELECT last_value FROM public.stable_id_seq;")==b"9\n"
        assert sql("SELECT count(*) FROM pg_constraint WHERE conrelid='public.sessions'::regclass AND contype='f';")==b"1\n"
        actual,aseq=extract(dump())
        from collections import Counter
        assert aseq==nseq and all(actual[n][0]==new[n][0] and Counter(actual[n][1])==Counter(new[n][1]) for n in new)
        print("R63_CI_PROTECTED_SCHEMA_CURRENT_DATA_RESTORE=PASS")
        # A foreign key violation in a changed COPY block must roll back
        # the entire schema/data script, not leave partially restored rows.
        bad={**new,"sessions":(new["sessions"][0],[(b"3",b"999",b"bad")])}
        invalid=r.compose(template,old,oseq,bad,nseq,frozenset({"sessions"}))
        result=subprocess.run([*psql,"--single-transaction","--file=-"],input=invalid,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        assert result.returncode!=0
        after,seq=extract(dump())
        assert seq==aseq and all(after[n][0]==actual[n][0] and Counter(after[n][1])==Counter(actual[n][1]) for n in actual)
        print("R63_CI_INVALID_FK_ATOMIC_ROLLBACK=PASS")
    finally:subprocess.run(["pg_ctl","-D",str(pg),"-m","immediate","-w","stop"],check=True,stdout=subprocess.DEVNULL)
