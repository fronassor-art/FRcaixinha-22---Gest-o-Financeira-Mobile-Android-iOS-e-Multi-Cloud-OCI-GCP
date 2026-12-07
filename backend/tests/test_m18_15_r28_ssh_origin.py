import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_r28_ssh_origin as r

def rule():
    return {"protocol":"6","source":"8.8.8.8/32","source_type":"CIDR_BLOCK",
        "is_stateless":False,"tcp_options":{"destination_port_range":{"min":22,"max":22},
        "source_port_range":None},"description":"existing"}
def state():
    return {"etag":"version-1","dest":"1.1.1.1","metadata":{"name":"test"},
        "ingress":[rule(),{"protocol":"1","source":"0.0.0.0/0"}],"egress":[{"protocol":"all"}]}

class Rules(unittest.TestCase):
    def test_only_source_changes(self):
        s=state();expected=copy.deepcopy(s);expected["ingress"][0]["source"]="9.9.9.9/32"
        self.assertEqual(r.plan(s,"9.9.9.9"),expected);self.assertEqual(s,state())
    def test_reject_wide_and_duplicate(self):
        for mutation in ({"source":"0.0.0.0/0"},{"protocol":"all"},{"is_stateless":True},
            {"source_type":"SERVICE_CIDR_BLOCK"},{"tcp_options":{"destination_port_range":{"min":20,"max":22}}}):
            s=state();s["ingress"][0].update(mutation)
            with self.assertRaises((r.Blocked,ValueError)):r.plan(s,"9.9.9.9")
        s=state();s["ingress"].append(rule())
        with self.assertRaises(r.Blocked):r.plan(s,"9.9.9.9")
    def test_consensus_requires_three_global_same(self):
        self.assertEqual(r.consensus(["9.9.9.9"]*3),"9.9.9.9")
        for sample in (["9.9.9.9"]*2,["9.9.9.9","8.8.8.8","9.9.9.9"],["127.0.0.1"]*3,["224.0.0.1"]*3):
            with self.assertRaises(r.Blocked):r.consensus(sample)
    def test_etag_required(self):
        s=state();s["etag"]=None
        with self.assertRaises(r.Blocked):r.plan(s,"9.9.9.9")

class Transaction(unittest.TestCase):
    def setUp(self):
        self.before=state();self.pin=r.digest(r.normalize(self.before))
        self.after=r.plan(self.before,"9.9.9.9");self.after["etag"]="version-2"
        self.write=Mock();self.persist=Mock()
    def run_change(self,read,approval=r.TOKEN):
        return r.apply_change(read,self.write,self.persist,"9.9.9.9",self.pin,approval)
    def test_success_preserves_other_rules(self):
        order=[]
        self.persist.side_effect=lambda record:order.append("journal")
        self.write.side_effect=lambda before,ip:order.append("write")
        self.assertEqual(self.run_change(Mock(side_effect=[self.before,self.before,self.after])),"UPDATED_VERIFIED")
        self.assertEqual(order,["journal","write"])
        self.write.assert_called_once_with(self.before,"9.9.9.9")
    def test_wrong_approval_no_read_or_write(self):
        read=Mock()
        with self.assertRaisesRegex(r.Blocked,"AUTHORIZATION"):self.run_change(read,"wrong")
        read.assert_not_called();self.write.assert_not_called();self.persist.assert_not_called()
    def test_stale_no_write(self):
        with self.assertRaisesRegex(r.Blocked,"STALE_PLAN"):self.run_change(Mock(return_value=self.after))
        self.write.assert_not_called();self.persist.assert_not_called()
    def test_drift_after_journal_no_write(self):
        with self.assertRaisesRegex(r.Blocked,"PRE_WRITE_DRIFT"):self.run_change(Mock(side_effect=[self.before,self.after]))
        self.persist.assert_called_once();self.write.assert_not_called()
    def test_failed_journal_no_write(self):
        self.persist.side_effect=OSError()
        with self.assertRaises(OSError):self.run_change(Mock(return_value=self.before))
        self.write.assert_not_called()
    def test_write_error_no_retry(self):
        self.write.side_effect=OSError()
        with self.assertRaises(OSError):self.run_change(Mock(return_value=self.before))
        self.write.assert_called_once();self.persist.assert_called_once()
    def test_post_drift_no_rollback_or_retry(self):
        self.after["egress"]=[]
        with self.assertRaisesRegex(r.Blocked,"POST_STATE_UNCONFIRMED"):self.run_change(Mock(side_effect=[self.before,self.before,self.after]))
        self.write.assert_called_once();self.persist.assert_called_once()
    def test_already_authorized_no_write(self):
        self.pin=r.digest(r.normalize(self.after))
        self.assertEqual(self.run_change(Mock(return_value=self.after)),"ALREADY_AUTHORIZED")
        self.write.assert_not_called();self.persist.assert_not_called()
    def test_journal_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp).resolve();p.chmod(0o700)
            record={"before":self.before,"expected_after":self.after}
            receipt=r.journal(record,p)
            files=list(p.iterdir());self.assertEqual(len(files),1)
            self.assertEqual(files[0].stat().st_mode&0o777,0o600)
            self.assertEqual(receipt,r.hashlib.sha256(files[0].read_bytes()).hexdigest())
            self.assertEqual(r.json.loads(files[0].read_bytes()),record)
if __name__=="__main__":unittest.main()
