import json
import sys
import unittest
from datetime import datetime,timedelta,timezone
from dataclasses import replace
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r25 as r

M=2**20
NOW=datetime(2026,12,6,tzinfo=timezone.utc)
H="a"*64

def inputs():
    return dict(full_cipher_bound=100*M,wal_bytes_daily_bound=0,segment_bytes=16*M,
                free_bytes=100*2**30,allocated_reusable_bytes=0,reserve_bytes=2**30)

def series():
    return [r.Base(NOW-timedelta(days=35-i),1,1,16*M,100+i*10,105+i*10,H) for i in range(36)]
def span(a=100,z=460):
    return r.Span(1,1,16*M,a,z,H)
def cover(bases,spans):
    return r.coverage(bases,spans,now=NOW,target=460)
def meta():
    return dict(scope=True,database_bytes=30*M,segment_bytes=16*M,wal_bytes=str(12*M),
                stats_seconds=2*r.DAY,archive_mode="off")

class Capacity(unittest.TestCase):
    def test_idle_still_budgets_switches(self):
        x=r.capacity(**inputs());self.assertEqual(x["segments_daily_scenario"],97)
        self.assertEqual(x["full_copies_budgeted"],37)
        self.assertTrue(x["scenario_fits"])
        self.assertEqual(x["operational_capacity"],"NOT_ATTESTED")
    def test_round_up_and_shortfall(self):
        x=r.capacity(**{**inputs(),"wal_bytes_daily_bound":16*M+1,"free_bytes":1})
        self.assertEqual(x["segments_daily_scenario"],99)
        self.assertEqual(x["shortfall_bytes"],x["required_bytes"]-1)
        self.assertFalse(x["scenario_fits"])
    def test_invalid_and_overflow(self):
        for update in (dict(segment_bytes=3),dict(reserve_bytes=0),dict(free_bytes=True),
                       dict(full_cipher_bound=r.MAX_BYTES),dict(wal_bytes_daily_bound=-1)):
            with self.assertRaises(r.b.Blocked):r.capacity(**{**inputs(),**update})
    def test_exact_capacity_boundary(self):
        n=r.capacity(**inputs())["required_bytes"]
        self.assertTrue(r.capacity(**{**inputs(),"free_bytes":n})["scenario_fits"])
        self.assertFalse(r.capacity(**{**inputs(),"free_bytes":n-1})["scenario_fits"])

class Retention(unittest.TestCase):
    def test_window_anchor_and_adjacent_ranges(self):
        x=cover(series(),[span(90,250),span(251,460)])
        self.assertTrue(x["declared_ranges_cover_window"])
        self.assertFalse(x["retention_attested"]);self.assertFalse(x["deletion_authorized"])
    def test_missing_anchor_and_daily_gap(self):
        self.assertIn("ANCHOR_MISSING",cover(series()[1:],[span()])["failures"])
        self.assertIn("DAILY_BASE_GAP",cover(series()[:4]+series()[5:],[span()])["failures"])
        self.assertIn("LATEST_BASE_STALE",cover(series()[:-2],[span()])["failures"])
    def test_old_anchor(self):
        a=series();a[0]=replace(a[0],completed_at=NOW-timedelta(days=37))
        self.assertIn("ANCHOR_TOO_OLD",cover(a,[span()])["failures"])
    def test_wal_gap_at_start_middle_end(self):
        for spans in ([span(101,460)],[span(100,200),span(202,460)],[span(100,459)]):
            self.assertIn("WAL_RANGE_GAP",cover(series(),spans)["failures"])
    def test_overlap_wrong_cluster_timeline_and_order(self):
        for spans in ([span(100,250),span(250,460)],[replace(span(),system_id=2)],
                      [replace(span(),timeline=2)],[span(300,460),span(100,299)]):
            with self.assertRaises(r.b.Blocked):cover(series(),spans)
    def test_bad_base(self):
        for x in (replace(series()[0],manifest_sha256="x"),replace(series()[0],first_wal_index=-1),
                  replace(series()[0],completed_at=NOW+timedelta(days=1)),
                  replace(series()[0],completed_at=NOW.replace(tzinfo=None))):
            with self.assertRaises(r.b.Blocked):cover([x]+series()[1:],[span()])
    def test_no_future_anchor(self):
        a=series();a[-1]=replace(a[-1],last_wal_index=461)
        with self.assertRaises(r.b.Blocked):cover(a,[span()])

class Metadata(unittest.TestCase):
    def test_observation_not_bound(self):
        x=r.assess(json.dumps(meta()).encode(),10*M,100*M)
        self.assertEqual(x["R25_WAL_DAILY_AVERAGE_NOT_BOUND"],str(6*M))
        self.assertEqual(x["R25_WAL_DAILY_BOUND"],"NOT_ATTESTED")
        self.assertEqual(x["R25_PRODUCTION"],"BLOCKED")
    def test_missing_or_short_interval(self):
        for update,expected in ((dict(stats_seconds=None),"UNAVAILABLE"),(dict(wal_bytes=None),"UNAVAILABLE"),
                               (dict(stats_seconds=1),"INSUFFICIENT_WINDOW")):
            x=r.assess(json.dumps({**meta(),**update}).encode(),0,1)
            self.assertEqual(x["R25_WAL_DAILY_AVERAGE_NOT_BOUND"],expected)
    def test_scope_and_strict_values(self):
        for update in (dict(scope=False),dict(wal_bytes="1.5"),dict(stats_seconds=-1),
                       dict(database_bytes=True),dict(segment_bytes=3),dict(secret="x")):
            with self.assertRaises(r.b.Blocked):r.assess(json.dumps({**meta(),**update}).encode(),0,1)
        with self.assertRaises(r.b.Blocked):r.assess(json.dumps(meta()).encode(),2,1)

if __name__=="__main__":unittest.main()
