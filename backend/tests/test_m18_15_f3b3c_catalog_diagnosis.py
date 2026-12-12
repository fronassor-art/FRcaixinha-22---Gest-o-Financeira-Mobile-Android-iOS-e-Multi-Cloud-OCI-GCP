import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b3c_catalog_diagnosis as m

def fixture(name="fixture",change=None,mode="changed"):
    ctx=dict(section="context",name="f3b3a_catalog_v1",**m.prior.OBSERVED)
    rows=[ctx]
    objects=[]
    for section in m.cap.CATALOG:
        count=1 if section in m.SECTIONS else 0
        digest="1"*64
        key=["relation",name] if section=="acl" else [name]*(m.SECTIONS.get(section,1))
        if section in m.SECTIONS:
            if section==change:
                digest="2"*64
                if mode=="missing":count=0
                elif mode=="extra":count=2
            if count:
                objects.append(dict(section="object",name=section,key=key,count=1,
                    sha256=digest if mode=="changed" else "1"*64))
            if count==2:
                objects.append(dict(section="object",name=section,key=key[:-1]+["extra"],count=1,sha256="3"*64))
        rows.append(dict(section="catalog",name=section,count=count,sha256=digest))
    return encode(rows+objects)

def encode(rows):
    return b"\n".join(m.cap.canonical(r) for r in rows)+b"\n"

def edit(raw,fn):
    rows=[json.loads(l) for l in raw.splitlines()]
    fn(rows)
    return encode(rows)

class Diagnosis(unittest.TestCase):
    def test_match(self):
        d=m.public_summary(m.diagnose(fixture(),fixture()))
        self.assertEqual(d["catalog_differences"],[])
        self.assertTrue(all(not any(v.values()) for v in d["groups"].values()))
    def test_all_five(self):
        for s in m.SECTIONS:
            with self.subTest(s=s):
                d=m.diagnose(fixture(),fixture(change=s))
                self.assertEqual(d["summary"]["catalog_differences"],[s])
                self.assertEqual(len(d["changes"][s]["changed"]),1)
    def test_missing(self):
        d=m.diagnose(fixture(),fixture(change="relations",mode="missing"))
        self.assertEqual(d["changes"]["relations"]["missing"],[("fixture",)])
    def test_extra(self):
        d=m.diagnose(fixture(),fixture(change="indexes",mode="extra"))
        self.assertEqual(d["changes"]["indexes"]["extra"],[("fixture","extra")])
    def test_acl_multiple_grants(self):
        def update(rows):
            for r in rows:
                if r["name"]=="acl":r["count"]=2
        raw=edit(fixture(),update)
        self.assertEqual(m.parse(raw)[3]["acl"][("relation","fixture")][0],2)
    def test_no_names_or_digests_public(self):
        result=m.public_summary(m.diagnose(fixture("private_name"),fixture("private_name",change="acl")))
        out=json.dumps(result)
        for v in ("private_name","sha256","1"*64,"2"*64):
            self.assertNotIn(v,out)
        self.assertEqual(result["production"],"BLOCKED")
    def test_historical(self):
        raw=fixture();aggregate=m.parse(raw)[0]
        historical=m.prior.ci_fixture(aggregate)
        self.assertEqual(m.diagnose(raw,raw,historical)["historical_source"],"MATCH_HISTORICAL_CATALOG")
        newer=fixture(change="acl")
        self.assertEqual(m.diagnose(newer,raw,historical)["historical_source"],"SOURCE_DRIFT_REVIEW_REQUIRED")
    def test_group_missing(self):
        raw=edit(fixture(),lambda r:r.pop())
        with self.assertRaises(m.Blocked):m.parse(raw)
    def test_duplicate(self):
        raw=edit(fixture(),lambda r:r.append(r[-1]))
        with self.assertRaises(m.Blocked):m.parse(raw)
    def test_unknown_section(self):
        raw=edit(fixture(),lambda r:r[-1].update(name="data"))
        with self.assertRaises(m.Blocked):m.parse(raw)
    def test_unknown_field(self):
        raw=edit(fixture(),lambda r:r[-1].update(definition="secret"))
        with self.assertRaises(m.Blocked):m.parse(raw)
    def test_invalid_acl_kind(self):
        raw=edit(fixture(),lambda rows:next(r for r in rows if r["section"]=="object" and r["name"]=="acl").update(key=["other","name"]))
        with self.assertRaises(m.Blocked):m.parse(raw)
    def test_nonunique(self):
        raw=edit(fixture(),lambda r:r[-1].update(count=2))
        with self.assertRaises(m.Blocked):m.parse(raw)
    def test_inconsistent(self):
        raw=edit(fixture(),lambda r:r[-1].update(sha256="a"*64))
        with self.assertRaises(m.Blocked):m.diagnose(fixture(),raw)
    def test_aggregate_unchanged_queries(self):
        for mode in ("ci","termux","oracle"):
            original=m.prior.oracle_sql() if mode=="oracle" else m.cap.sql(mode)
            sql=m.sql(mode)
            self.assertTrue(sql.startswith(original[:-len("ROLLBACK;\n")]))
            self.assertEqual(sql.count("ROLLBACK;"),1)
            self.assertEqual(sql.count("'section','object'"),5)
            for forbidden in ("FROM ONLY","pg_authid","\\gexec","COMMIT;"):
                self.assertNotIn(forbidden,sql)
    def test_no_operational_cli(self):
        with self.assertRaises(m.Blocked):m.main(["--oracle-capture-private"])
        with patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            with self.assertRaises(m.Blocked):m.main(["--ci-sql"])
    def test_truncated(self):
        with self.assertRaises(m.Blocked):m.parse(fixture()[:-1])
if __name__=="__main__":unittest.main()
