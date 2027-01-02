"""Synthetic readiness fixtures. No live services, network or database."""
import os
import pathlib
import select
import stat
import sys
import time
import types
import unittest
from unittest.mock import patch

here=pathlib.Path(__file__).resolve().parent
scripts=here.parent/'scripts'
sys.path.insert(0,str(scripts if scripts.is_dir() else here))
import frfinance_r105b76_readiness as r


def need(ok,reason):
    if not ok:raise RuntimeError(reason)


class Tests(unittest.TestCase):
    def setUp(self):
        self.now=0;self.closed=[];self.polls=[];self.checks=[];self.observations=[]
        self.exe='/usr/bin/python3';self.pid=22;self.owner=1001;self.mode=stat.S_IFSOCK|0o660;self.listen=42;self.birth=1
        self.poll=types.SimpleNamespace(register=lambda *x:None,poll=lambda *x:self.polls)
        self.unit={'ActiveState':'active','FragmentPath':'/fixture/api','PrivateNetwork':'yes','Restart':'no','DropInPaths':''}
        fakeos=types.SimpleNamespace(pidfd_open=lambda pid:7,close=self.closed.append,readlink=lambda p:self.exe)
        self.lib=types.SimpleNamespace(svc=lambda n:dict(self.unit,MainPID=str(self.pid)),process_start=lambda pid:self.birth,EXEC_TRANSIENT_PATHS={'/usr/bin/env'},PY=types.SimpleNamespace(resolve=lambda:pathlib.Path('/usr/bin/python3')),SOCK=types.SimpleNamespace(lstat=lambda:types.SimpleNamespace(st_mode=self.mode,st_uid=self.owner)),pwd=types.SimpleNamespace(getpwnam=lambda n:types.SimpleNamespace(pw_uid=1001)),exists=lambda p:True,active=lambda n:self.pid,check_private=lambda pid,ports:self.checks.append((pid,ports)))
        self.guard=types.ModuleType(r.GUARD);self.guard.unix_table=lambda p:'';self.guard.socket_inodes=lambda p:{42};self.guard.unix_listener=lambda *a,**kw:self.observe(kw);self.guard.verify_socket=lambda *a:None
        g=dict(os=fakeos,stat=stat,P=pathlib.Path,API='api',API_UNIT=pathlib.Path('/fixture/api'),need=need)
        exec(compile(b'class Runtime:\n'+r.WAIT,'fixture','exec'),g)
        self.runtime=g['Runtime']();self.runtime.l=self.lib;self.runtime.peer={'uid':123}
    def observe(self,kw):
        self.observations.append(kw);return self.listen
    def sleep(self,seconds):self.now+=seconds
    def run_wait(self):
        with patch.dict(sys.modules,{r.GUARD:self.guard}),patch.object(time,'clock_gettime',lambda c:self.now),patch.object(time,'sleep',self.sleep),patch.object(select,'poll',lambda:self.poll):
            return self.runtime.wait_api_ready()
    def test_ready(self):
        self.assertIsNone(self.run_wait());self.assertEqual(self.closed,[7]);self.assertEqual(self.observations,[{'allow_pending':True}])
    def test_delayed_listener(self):
        self.listen=None
        def sleep(seconds):
            self.now+=seconds;self.listen=42
        self.sleep=sleep;self.run_wait();self.assertGreater(self.now,0);self.assertEqual(len(self.observations),2)
    def test_transient_exec(self):
        self.exe='/usr/bin/env'
        def sleep(seconds):self.now+=seconds;self.exe='/usr/bin/python3'
        self.sleep=sleep;self.run_wait();self.assertEqual(len(self.observations),1);self.assertGreater(self.now,0)
    def test_timeout(self):
        self.listen=None
        with self.assertRaisesRegex(RuntimeError,'API_READINESS_TIMEOUT'):self.run_wait()
        self.assertEqual(self.closed,[7]);self.assertGreaterEqual(self.now,15)
    def test_pid_change(self):
        self.listen=None
        def sleep(seconds):self.now+=seconds;self.pid=23
        self.sleep=sleep
        with self.assertRaisesRegex(RuntimeError,'PROCESS_DRIFT'):self.run_wait()
    def test_exited(self):
        self.polls=[(7,1)]
        with self.assertRaisesRegex(RuntimeError,'PROCESS_DRIFT'):self.run_wait()
        self.assertEqual(self.closed,[7])
    def test_wrong_executable(self):
        self.exe='/bin/unapproved'
        with self.assertRaisesRegex(RuntimeError,'EXECUTABLE'):self.run_wait()
        self.assertFalse(self.observations)
    def test_wrong_owner(self):
        self.owner=1002
        with self.assertRaisesRegex(RuntimeError,'SOCKET_SCOPE'):self.run_wait()
    def test_wrong_mode(self):
        self.mode=stat.S_IFREG|0o600
        with self.assertRaisesRegex(RuntimeError,'SOCKET_SCOPE'):self.run_wait()
    def test_unexpected_acl_not_retried(self):
        def reject(*a):raise RuntimeError('SOCKET_ACL')
        self.guard.verify_socket=reject
        with self.assertRaisesRegex(RuntimeError,'SOCKET_ACL'):self.run_wait()
        self.assertEqual(self.now,0);self.assertEqual(self.closed,[7])
    def test_wrong_unit(self):
        self.unit['PrivateNetwork']='no'
        with self.assertRaisesRegex(RuntimeError,'READINESS_UNIT'):self.run_wait()
        self.assertFalse(self.closed)
    def test_source_pin(self):
        with self.assertRaisesRegex(ValueError,'R105B69_MODULE_MANIFEST'):r.transform({r.RUNTIME:b'pass'})
    def test_anchor(self):
        for raw in (b'',b'aa'):
            with self.assertRaisesRegex(ValueError,'SOURCE_ANCHOR'):r.once(raw,b'a',b'b')
        self.assertEqual(r.once(b'a',b'a',b'b'),b'b')


if __name__=='__main__':unittest.main(verbosity=2)
