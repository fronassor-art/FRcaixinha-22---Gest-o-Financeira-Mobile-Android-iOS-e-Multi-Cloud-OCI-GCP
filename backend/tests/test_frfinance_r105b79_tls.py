"""Synthetic tests; no public network, services, keys or database."""
import hashlib
import pathlib
import socket
import ssl
import sys
import time
import types
import unittest
from unittest.mock import patch

here=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(here.parent/'scripts' if (here.parent/'scripts').is_dir() else here))
import frfinance_r105b79_tls as m


def policy():return {'inventory_sha256':'1'*64,'owner_uid':123,'owner_gid':123,'counts':{'dirs':2,'files':1,'other_owner':0,'group_world_writable':0,'nonprivate_file':0},'account_keys':1,'certificate':'ABSENT','domain_key':'ABSENT'}


class Tests(unittest.TestCase):
    def setUp(self):
        self.now=0;self.calls=0;self.failures=[];self.dns={'192.0.2.1'};self.der=b'fixture public cert';self.alpn='http/1.1';self.tls='TLSv1.3'
        outer=self
        class Connection:
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def settimeout(self,t):pass
            def version(self):return outer.tls
            def selected_alpn_protocol(self):return outer.alpn
            def getpeercert(self,binary_form=False):return outer.der
        self.conn=Connection()
        def wrap(raw,server_hostname):
            self.assertEqual(server_hostname,'api.frfinance.com.br');self.calls+=1
            if self.failures:raise self.failures.pop(0)
            return self.conn
        g=dict(socket=socket,ssl=ssl,hashlib=hashlib,HOST='api.frfinance.com.br',ipv4=lambda ip:ip,need=m.need)
        exec(compile(b'class Wire:\n'+m.TLS_WAIT,'fixture','exec'),g);self.wire=g['Wire']();self.wire.dns=lambda:self.dns;self.wire.ctx=types.SimpleNamespace(wrap_socket=wrap)
    def run_wait(self):
        with patch.object(socket,'create_connection',lambda *a,**k:self.conn),patch.object(time,'clock_gettime',lambda c:self.now),patch.object(time,'sleep',lambda t:setattr(self,'now',self.now+t)):
            return self.wire.wait_certificate('192.0.2.1')
    def alert(self,reason):
        e=ssl.SSLError(1,'fixture');e.reason=reason;return e
    def test_ready(self):self.assertEqual(self.run_wait(),m.sha(self.der));self.assertEqual(self.calls,1)
    def test_pending(self):self.failures=[self.alert('TLSV1_ALERT_INTERNAL_ERROR')]*2;self.assertEqual(self.run_wait(),m.sha(self.der));self.assertEqual(self.calls,3)
    def test_timeout(self):
        self.failures=[self.alert('TLSV1_ALERT_INTERNAL_ERROR')]*100
        with self.assertRaisesRegex(ValueError,'TLS_READINESS_TIMEOUT'):self.run_wait()
        self.assertEqual(self.now,35)
    def test_bad_cert(self):
        self.failures=[ssl.SSLCertVerificationError(1,'fixture')]
        with self.assertRaises(ssl.SSLCertVerificationError):self.run_wait()
        self.assertEqual(self.calls,1)
    def test_other_alert(self):
        self.failures=[self.alert('WRONG_VERSION_NUMBER')]
        with self.assertRaises(ssl.SSLError):self.run_wait()
        self.assertEqual(self.calls,1)
    def test_wrong_dns(self):
        self.dns={'192.0.2.2'}
        with self.assertRaisesRegex(ValueError,'DNS_MISMATCH'):self.run_wait()
        self.assertEqual(self.calls,0)
    def test_bad_alpn(self):
        self.alpn='h2'
        with self.assertRaisesRegex(ValueError,'TLS_READINESS_SCOPE'):self.run_wait()
    def test_no_cert(self):
        self.der=b''
        with self.assertRaisesRegex(ValueError,'TLS_READINESS_CERT'):self.run_wait()
    def test_policy(self):self.assertEqual(m.validate_policy(policy()),m.canonical(policy()))
    def test_policy_denials(self):
        for k,v in [('account_keys',2),('owner_uid',0),('certificate','PRESENT'),('domain_key','PRESENT'),('inventory_sha256','0'*64)]:
            p=policy();p[k]=v
            with self.assertRaises(ValueError):m.validate_policy(p)
        p=policy();p['counts']['other_owner']=1
        with self.assertRaises(ValueError):m.validate_policy(p)
    def test_manifest(self):
        with self.assertRaisesRegex(ValueError,'R105B76_MODULE_MANIFEST'):m.patch_modules({}, {},policy())
    def test_source_pin(self):
        with self.assertRaisesRegex(ValueError,'AUDIT_SOURCE_PIN'):m.storage_source({k:b'bad' for k in m.PINS},policy())
    def test_guard(self):
        p=policy();inv=(p['inventory_sha256'],p['counts'],123,123);state=[inv];g=dict(P=pathlib.Path,need=m.need,CUSTODY_POLICY=p,public_storage=lambda:(1,2),strict_acl=lambda p:None,storage_inventory=lambda p:state[0],audit_tree=lambda *a:({'files':1,'key_metadata':False,'account_keys_metadata':1},None));exec(m.CUSTODY,g);g['attest_preserved_storage']();state[0]=('2'*64,*inv[1:])
        with self.assertRaisesRegex(ValueError,'PRESERVED_STORAGE_PIN'):g['attest_preserved_storage']()
    def test_domain_key_denied(self):
        p=policy();inv=(p['inventory_sha256'],p['counts'],123,123);g=dict(P=pathlib.Path,need=m.need,CUSTODY_POLICY=p,public_storage=lambda:(1,2),strict_acl=lambda p:None,storage_inventory=lambda p:inv,audit_tree=lambda *a:({'files':1,'key_metadata':True,'account_keys_metadata':1},None));exec(m.CUSTODY,g)
        with self.assertRaisesRegex(ValueError,'PRESERVED_ACME_SCOPE'):g['attest_preserved_storage']()


if __name__=='__main__':unittest.main(verbosity=2)
