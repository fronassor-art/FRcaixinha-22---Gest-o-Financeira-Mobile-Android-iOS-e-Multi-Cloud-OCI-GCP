import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r20 as r
import frfinance_m18_15_f3b4_r5 as s
import frfinance_m18_15_f3b4_r6 as t

class ProtectedRestore(unittest.TestCase):
    def test_bundle_is_distinct(self):
        h="a"*40
        files={n:b"fixture" for n in t.PROTECTED_FILES}
        self.assertEqual(len(files),31)
        raw=t.bundle(h,files,reconstruct="protected")
        self.assertEqual(t.decode_bundle(raw,h,t.sha(raw),reconstruct="protected"),files)
        for mode in (True,False):
            with self.assertRaises(t.Blocked):
                t.decode_bundle(raw,h,t.sha(raw),reconstruct=mode)
    def test_receipt_modes_are_distinct(self):
        modes=(False,True,"protected")
        markers=(s.MARKERS,s.RECONSTRUCTION_MARKERS,s.PROTECTED_MARKERS)
        self.assertEqual(len({t.receipt(m) for m in modes}),3)
        self.assertNotEqual(t.PROTECTED_APPROVAL,t.RECONSTRUCTION_APPROVAL)
        for m,mark in zip(modes,markers):
            raw=("\n".join(mark)+"\n").encode()
            s.require_result(0,raw,reconstruct=m)
            for other in modes:
                if other!=m:
                    with self.assertRaises(r.b.Blocked):s.require_result(0,raw,reconstruct=other)
        with self.assertRaisesRegex(r.b.Blocked,"R5_WORKER_CROSS_MODE"):
            s.require_result(0,("\n".join((s.MARKERS[1],*s.PROTECTED_MARKERS))+"\n").encode(),reconstruct="protected")
    def test_candidate_archive_not_original(self):
        source=b"old-fingerprints";target=b"protected-fingerprints"
        old=b"PGDMPold";new=b"PGDMPnew"
        tables={"sample":(("id",),[(b"1",)])}
        report={"data":{"sample":(1,"a"*64)},"sequences":{}}
        seen=[]
        def restore(raw):seen.append(raw)
        def execute(raw,before,read,apply):
            self.assertEqual((raw,before),(new,target))
            self.assertEqual(read(),target)
            apply(raw)
            self.assertEqual(read(),target)
        with patch.object(r.b,"parse",return_value=report),patch.object(r.b,"compare",return_value={}),patch.object(r.r19,"preflight"),patch.object(r.r19,"build_sql",return_value=b"fixture"),patch.object(r.r19,"verify_rows"),patch.object(r.r3,"execute",side_effect=execute):
            result=r.rehearse(old,source,lambda:(target,{},{"name":"postgres"}),lambda:new,lambda raw:(tables,{}),restore,lambda:None,oracle=False,typed_query=lambda sql:b"proof")
        self.assertEqual(seen,[new])
        self.assertEqual(result["archive"],"MEMORY_ONLY_NOT_RETAINED")
    def test_reject_candidate_different_rows_before_restore(self):
        original=b"PGDMPold";new=b"PGDMPnew"
        def extract(raw):return ({"sample":(("id",),[(b"1" if raw==original else b"2",)])},{})
        with patch.object(r.b,"parse",return_value={}),patch.object(r.r19,"preflight"),patch.object(r.r19,"build_sql",return_value=b"fixture"),patch.object(r.r19,"verify_rows",side_effect=r.b.Blocked("R19_ROW_FINGERPRINT_MISMATCH")),patch.object(r.r3,"execute") as restore:
            with self.assertRaisesRegex(r.b.Blocked,"R19_ROW_FINGERPRINT_MISMATCH"):
                r.rehearse(original,b"source",lambda:(b"target",{},{"name":"postgres"}),lambda:new,extract,lambda raw:None,lambda:None,oracle=False,typed_query=lambda sql:b"wrong")
            restore.assert_not_called()
    def test_drift_blocks(self):
        with patch.object(r.b,"compare",return_value={"data":["sample"]}):
            with self.assertRaisesRegex(r.b.Blocked,"R20_CANDIDATE_DRIFT"):r.same(b"a",b"b")
    def test_copy_multiset_preserves_multiplicity(self):
        a={"x":(("id",),[(b"1",),(None,),(b"1",)])}
        self.assertTrue(r.rows_match(a,{"x":(("id",),[(None,),(b"1",),(b"1",)])}))
        self.assertFalse(r.rows_match(a,{"x":(("id",),[(None,),(None,),(b"1",)])}))
    def test_only_internal_fk_oid_normalized(self):
        a={"x":{"triggers":[["RI_ConstraintTrigger_a_123","O",True,False],["business","O",False,True]]}}
        z={"x":{"triggers":[["business","O",False,True],["RI_ConstraintTrigger_a_456","O",True,False]]}}
        self.assertEqual(r.stable_metadata(a),r.stable_metadata(z))
        z["x"]["triggers"][0][1]="D"
        self.assertNotEqual(r.stable_metadata(a),r.stable_metadata(z))
        z["x"]["triggers"][0][1]="O"
        z["x"]["triggers"][1][2]=False
        self.assertNotEqual(r.stable_metadata(a),r.stable_metadata(z))
    def test_typed_equivalence_for_different_copy_bytes(self):
        old={"x":(("ts",),[(b"2026-12-06 10:00:00+00",)])}
        new={"x":(("ts",),[(b"2026-12-06 07:00:00-03",)])}
        with patch.object(r.r19,"preflight") as pre,patch.object(r.r19,"build_sql",return_value=b"fixture") as build,patch.object(r.r19,"verify_rows") as verify:
            proof=r.verify_candidate(new,{},{"source":1},{"target":1},{},old,{},lambda sql:b"proof",lambda:None,oracle=False)
        self.assertEqual(proof,"TYPED_FINGERPRINTS_MATCH")
        pre.assert_called_once()
        build.assert_called_once_with(new,{},oracle=False)
        verify.assert_called_once_with(b"proof",{"source":1})
    def test_identical_bytes_still_require_typed_proof(self):
        rows={"x":(("id",),[(b"1",)])}
        with patch.object(r.r19,"preflight"),patch.object(r.r19,"build_sql",return_value=b"fixture"),patch.object(r.r19,"verify_rows",side_effect=r.b.Blocked("R19_ROW_FINGERPRINT_MISMATCH")):
            with self.assertRaisesRegex(r.b.Blocked,"R19_ROW_FINGERPRINT_MISMATCH"):
                r.verify_candidate(rows,{}, {}, {}, {},rows,{},lambda sql:b"bad",lambda:None,oracle=False)
    def test_sequence_divergence_never_runs_typed_query(self):
        with patch.object(r.r19,"preflight"),patch.object(r.r19,"build_sql") as build:
            with self.assertRaisesRegex(r.b.Blocked,"R20_ARCHIVE_SEQUENCE"):
                r.verify_candidate({},{"seq":(2,True)},{},{},{},{},{"seq":(1,True)},lambda sql:b"",lambda:None,oracle=False)
            build.assert_not_called()
    def test_column_scope_still_blocks(self):
        source={"data":{"x":(1,"a"*64)},"sequences":{},"catalog":{},"context":{}}
        rows={"x":(("other",),[(b"1",)])}
        metadata={"x":{"columns":[["id","","",True]]}}
        with self.assertRaisesRegex(r.b.Blocked,"R19_COLUMN_SCOPE"):
            r.verify_candidate(rows,{},source,source,metadata,rows,{},lambda sql:b"",lambda:None,oracle=False)
    def test_invalid_mode_blocks(self):
        with self.assertRaises(t.Blocked):t.receipt("unknown")
        with self.assertRaises(r.b.Blocked):s.worker_mode("unknown")

if __name__=="__main__":unittest.main()
