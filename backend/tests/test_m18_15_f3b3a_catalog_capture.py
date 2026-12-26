import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b3a_catalog_capture as m

def rows():
    a=[dict(section="context",name="f3b3a_catalog_v1",tables=2,rls_tables=1,
            forced_rls_tables=1,technical_roles=3,unsupported_relations=0,
            other_user_schemas=0,wal_level="replica",archive_mode="off",archive_configured=False)]
    return a+[dict(section="catalog",name=n,count=1,sha256="a"*64) for n in m.CATALOG]

def raw(a):
    return ("\n".join(json.dumps(r) for r in a)+"\n").encode()

class Capture(unittest.TestCase):
    def test_sections(self):
        self.assertEqual(len(m.parse(raw(rows()))[1]),16)
    def test_same(self):
        self.assertEqual(m.compare(raw(rows()),raw(list(reversed(rows())))),set())
    def test_changed(self):
        a=rows();a[1]["sha256"]="b"*64
        self.assertEqual(m.compare(raw(rows()),raw(a)),{a[1]["name"]})
    def test_hmac_key_change(self):
        _,a=m.parse(raw(rows()))
        self.assertNotEqual(m.protect(a,b"a"*32),m.protect(a,b"b"*32))
    def test_hmac_no_plain_digest(self):
        _,a=m.parse(raw(rows()))
        self.assertNotIn("a"*64,json.dumps(m.protect(a,b"a"*32)))
    def test_bad_key(self):
        with self.assertRaises(m.Blocked):m.protect(m.parse(raw(rows()))[1],b"short")
    def test_missing(self):
        with self.assertRaises(m.Blocked):m.parse(raw(rows()[:-1]))
    def test_duplicate(self):
        a=rows()
        with self.assertRaises(m.Blocked):m.parse(raw(a+a[-1:]))
    def test_context_duplicate(self):
        a=rows()
        with self.assertRaises(m.Blocked):m.parse(raw(a+a[:1]))
    def test_bad_role_count(self):
        a=rows();a[0]["technical_roles"]=2
        with self.assertRaises(m.Blocked):m.parse(raw(a))
    def test_bad_context(self):
        a=rows();a[0]["archive_mode"]="secret"
        with self.assertRaises(m.Blocked):m.parse(raw(a))
    def test_bad_hash(self):
        a=rows();a[-1]["sha256"]="invalid"
        with self.assertRaises(m.Blocked):m.parse(raw(a))
    def test_unknown_field(self):
        a=rows();a[-1]["body"]="not exported"
        with self.assertRaises(m.Blocked):m.parse(raw(a))
    def test_truncated(self):
        with self.assertRaises(m.Blocked):m.parse(raw(rows())[:-1])
    def test_ci_scope(self):
        s=m.sql("ci")
        self.assertIn("current_database()='frfinance_f2b_ci'",s)
        self.assertNotIn("frcaixinha_aistudio_dev",s)
    def test_operational_identity(self):
        s=m.sql("termux")
        for term in ("frcaixinha_aistudio_dev","frc_ai_owner","127.0.0.1","5433",
                     "frcaixinha_aistudio_pg18","REPEATABLE READ READ ONLY","SET LOCAL row_security = on"):
            self.assertIn(term,s)
        for term in ("FROM ONLY","\\gexec","pg_authid","row_security = off","COMMIT;"):
            self.assertNotIn(term,s)
        self.assertTrue(s.endswith("ROLLBACK;\n"))
    def test_no_operational_sql_generator_cli(self):
        for args in (["--termux-sql"],["--oracle-readonly"],["--apply"],["--restore"]):
            with self.assertRaises(m.Blocked):m.main(args)
    def test_ci_gate(self):
        with patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            with self.assertRaises(m.Blocked):m.main(["--ci-sql"])
    def test_review_no_capture(self):
        with patch.object(m,"capture") as f,contextlib.redirect_stdout(io.StringIO()) as out:
            m.main(["--review"])
        f.assert_not_called()
        self.assertIn("SPECIFIC_REQUIRED",out.getvalue())
    def test_wrong_head(self):
        with self.assertRaises(m.Blocked):m.preflight("bad")
    def test_confirmation_denied(self):
        with patch.object(m,"preflight"),patch.object(m,"private_dir"),patch("builtins.input",return_value="no"),patch.object(m.subprocess,"run") as run:
            with self.assertRaises(m.Blocked):m.capture("a"*40)
        run.assert_not_called()
    def test_private_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);record={"synthetic":"fixture"}
            n=m.persist(p,record)
            self.assertEqual(json.loads((p/n).read_bytes()),record)
            self.assertEqual((p/n).stat().st_mode&0o777,0o600)
            with patch.object(m.secrets,"token_hex",return_value=n.removeprefix("F3B3A_catalog_").removesuffix(".json")):
                with self.assertRaises(FileExistsError):m.persist(p,{"different":True})
            self.assertEqual(json.loads((p/n).read_bytes()),record)
    def test_public_receipt_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);p.chmod(0o755)
            with self.assertRaises(m.Blocked):m.persist(p,{})
            self.assertEqual(list(p.iterdir()),[])
    def test_link_receipt_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);real=p/"real";real.mkdir(mode=0o700);link=p/"link";link.symlink_to(real)
            with self.assertRaises(m.Blocked):m.persist(link,{})

if __name__=="__main__":unittest.main()
