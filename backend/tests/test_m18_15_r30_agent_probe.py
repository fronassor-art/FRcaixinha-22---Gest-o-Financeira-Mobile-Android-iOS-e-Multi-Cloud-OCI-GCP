import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_r30_agent_probe as r
H="a"*40
def receipt():
    return "\n".join(["R30_HEAD="+H]+[k+"="+v for k,v in zip(r.FIELDS,("ROOT","ARM64","NOBLE","YES","YES","READABLE","EXECUTABLE","YES"))])+"\n"
def execution(text="hello\n",**kw):
    x=dict(instance_id="vm",instance_agent_command_id="cmd",lifecycle_state="SUCCEEDED",delivery_state="ACKED",content=N(exit_code=0,output_type="TEXT",text=text));x.update(kw);return N(**x)
class Probe(unittest.TestCase):
    def test_fixed_script(self):
        s=r.probe(H)
        self.assertLessEqual(len(s.encode()),4096)
        self.assertNotIn("sudo -",s);self.assertNotIn("psql",s);self.assertNotIn("systemctl",s)
        subprocess.run(["sh","-n"],input=s,text=True,check=True)
    def test_probe_rejects_head_injection(self):
        with self.assertRaises(r.Blocked):r.probe("a; ls")
    def test_root_candidate_not_acceptance(self):
        self.assertEqual(r.parse_probe(receipt(),H)["R30_R27_ROOT_REVIEW"],"CANDIDATE")
    def test_nonroot_never_infer_sudo(self):
        self.assertEqual(r.parse_probe(receipt().replace("UID=ROOT","UID=NONROOT"),H)["R30_R27_ROOT_REVIEW"],"NOT_ATTESTED")
    def test_no_source_access(self):
        self.assertEqual(r.parse_probe(receipt().replace("SOURCE_ACCESS=READABLE","SOURCE_ACCESS=NOT_ATTESTED"),H)["R30_R27_ROOT_REVIEW"],"NOT_ATTESTED")
    def test_output_scope(self):
        for bad in (receipt().replace(H,"b"*40),receipt()+"extra\n",receipt().replace("R30_END=YES","R30_END=NO"),receipt().replace("R30_ARCH=ARM64","R30_ARCH=unknown"),"A"*1025):
            with self.assertRaises(r.Blocked):r.parse_probe(bad,H)
    def test_budget_never_authorizes_inline(self):
        self.assertEqual(r.transport_budget(b"abc")["inline_review"],"NOT_IMPLEMENTED")
        self.assertEqual(r.transport_budget(os.urandom(8192))["inline_review"],"NOT_SUPPORTED")
class Lifecycle(unittest.TestCase):
    def test_pending_and_expired(self):
        self.assertIsNone(r.execution_text(execution(lifecycle_state="ACCEPTED",delivery_state="VISIBLE"),"vm","cmd"))
        with self.assertRaises(r.Blocked):r.execution_text(execution(lifecycle_state="ACCEPTED",delivery_state="EXPIRED"),"vm","cmd")
    def test_wrong_target_or_unacked(self):
        for e in (execution(instance_id="other"),execution(instance_agent_command_id="other"),execution(delivery_state="VISIBLE"),execution(content=N(exit_code=1,output_type="TEXT",text="hello"))):
            with self.assertRaises(r.Blocked):r.execution_text(e,"vm","cmd")
    def test_prior_receipt(self):
        marker="FR_FINANCE_R29_1_"+"a"*32
        cmd=N(id="cmd",display_name=r.PRIOR_NAME,compartment_id="cid",target=N(instance_id="vm"),content=N(source=N(text="#!/bin/bash\nset -eu\nprintf '%s\\n' '"+marker+"'\n")))
        with patch.object(r,"PRIOR_PIN",r.fp("cmd")):
            self.assertTrue(r.prior_receipt(cmd,execution(marker+"\n"),"vm","cid"))
            self.assertFalse(r.prior_receipt(cmd,execution(lifecycle_state="ACCEPTED",delivery_state="VISIBLE"),"vm","cid"))
            with self.assertRaises(r.Blocked):r.prior_receipt(cmd,execution("wrong"),"vm","cid")
            cmd.content.source.text+="id\n"
            with self.assertRaises(r.Blocked):r.prior_receipt(cmd,execution(marker),"vm","cid")
class Dispatch(unittest.TestCase):
    def setUp(self):
        self.record=r.intent_record(H,"vm","cid");self.create=Mock();self.persist=Mock();self.read=Mock(return_value=[])
    def invoke(self,approval=r.TOKEN):return r.dispatch_once(self.read,self.create,self.persist,self.record,approval)
    def test_one_attempt(self):
        order=[];self.persist.side_effect=lambda x:order.append("persist");self.create.side_effect=lambda x:order.append("create")
        self.invoke();self.assertEqual(order,["persist","create"]);self.create.assert_called_once_with(r.sha(r.canonical(self.record)))
    def test_no_approval_no_operation(self):
        with self.assertRaises(r.Blocked):self.invoke("wrong")
        self.read.assert_not_called();self.create.assert_not_called();self.persist.assert_not_called()
    def test_existing_no_operation(self):
        self.read.return_value=[1]
        with self.assertRaises(r.Blocked):self.invoke()
        self.create.assert_not_called();self.persist.assert_not_called()
    def test_drift_after_intent(self):
        self.read.side_effect=[[],[1]]
        with self.assertRaises(r.Blocked):self.invoke()
        self.create.assert_not_called();self.persist.assert_called_once()
    def test_uncertain_no_retry(self):
        self.create.side_effect=TimeoutError()
        with self.assertRaises(TimeoutError):self.invoke()
        self.create.assert_called_once();self.persist.assert_called_once()
    def test_durable_intent_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp).resolve()/"intent.json";p.parent.chmod(0o700)
            r.persist_intent(self.record,p)
            self.assertEqual(r.read_intent(p),self.record)
            self.assertEqual(p.stat().st_mode&0o777,0o600)
            with self.assertRaises(FileExistsError):r.persist_intent({},p)
            self.assertEqual(r.read_intent(p),self.record)
            p.chmod(0o644)
            with self.assertRaises(r.Blocked):r.read_intent(p)
if __name__=="__main__":unittest.main()
