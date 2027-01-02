"""R105C386 synthetic tests only; no commercial secret or external I/O."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import unittest
from unittest.mock import patch, MagicMock
from fastapi import FastAPI
import httpx

from backend.app import r105c386_mp_identity as probe
from backend.app import r105c382_systemd_mp as custody
from backend.scripts import frfinance_r105c386_caddy_candidate as caddy

TENANT="11111111-1111-4111-8111-111111111111"
NONCE="a"*64
TOKEN="APP_USR-SYNTHETIC_NOT_REAL_1234"
NOW=1770000000
DIGEST=lambda v:hashlib.sha256(v.encode()).hexdigest()
ENV=dict(FRFINANCE_MEMBER_READONLY_PILOT="1",FRFINANCE_MEMBER_READ_CONTRACTS="1",
 ENVIRONMENT="staging",PRODUCTION="BLOCKED",PIX_REAL="OFF",
 PAGAMENTOS_REAIS="OFF",ATIVACAO_REAL="OFF",FR_FINANCE_REAL_PAYMENTS="OFF",
 FR_FINANCE_PIX_REAL="0",FR_FINANCE_REAL_USER_ACTIVATION="0",
 CREDENTIALS_DIRECTORY=custody.CREDENTIAL_DIR,FRFINANCE_R105C386_IDENTITY_ONLY="1")

def permit(**changes):
    return json.dumps(dict(version=1,purpose="OFFICIAL_TENANT_IDENTITY_ONLY",
        official_tenant_id=TENANT,account_fingerprint=DIGEST("12345"),
        nonce_sha256=DIGEST(NONCE),issued_at=NOW-1,expires_at=NOW+100,
        **{} ) | changes).encode()

def envelope(**changes):
    return json.dumps(dict(version=1,purpose="TENANT_FINANCIAL",tenant_id=TENANT,
        provider_account_id="12345",access_token=TOKEN)|changes).encode()

class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.app=FastAPI()
        self.app.include_router(probe.router)
        probe._used=False

    def tearDown(self):
        probe._used=False

    def call(self,nonce=NONCE,host="127.0.0.1",url=None,headers=None):
        async def request():
            transport=httpx.ASGITransport(app=self.app,client=(host,4321))
            async with httpx.AsyncClient(transport=transport,
                base_url="http://127.0.0.1:8000") as c:
                return await c.post(url or probe.ROUTE,
                    headers={"x-fr-identity-probe":nonce,**(headers or {})})
        return asyncio.run(request())

    def test_default_disabled_no_read(self):
        with patch.dict(os.environ,{},clear=True),patch.object(custody,"_read_credential") as r:
            self.assertEqual(self.call().status_code,404)
            r.assert_not_called()

    def test_flags_root_and_directory(self):
        with patch.dict(os.environ,ENV,clear=True),patch.object(os,"geteuid",return_value=123):
            self.assertTrue(probe._enabled())
            for k,v in (("PIX_REAL","ON"),("PRODUCTION","ACTIVE"),
                ("FRFINANCE_R105C386_IDENTITY_ONLY","0"),("CREDENTIALS_DIRECTORY","/tmp"),
                ("FR_FINANCE_REAL_PAYMENTS","ON"),("FRCAIXINHA_TEST_AUTH","1"),
                ("FRFINANCE_MEMBER_READONLY_PILOT","0"),("FRFINANCE_MEMBER_READ_CONTRACTS","0")):
                with patch.dict(os.environ,{k:v}):
                    self.assertFalse(probe._enabled())
        with patch.dict(os.environ,ENV,clear=True),patch.object(os,"geteuid",return_value=0):
            self.assertFalse(probe._enabled())

    def test_permit_shape_expiry_duplicates(self):
        self.assertEqual(probe._permit(permit(),NOW).tenant_id,TENANT)
        for raw in (permit(version=True),permit(expires_at=NOW),permit(expires_at=NOW+9999),
                    permit(purpose="PAYMENTS"),permit(official_tenant_id="invalid"),
                    permit(extra=True),b'{"version":1,"version":1}'):
            with self.assertRaises(probe.ProbeBlocked):
                probe._permit(raw,NOW)

    def test_material_scope_redacted(self):
        p=probe._permit(permit(),NOW)
        self.assertNotIn(TOKEN,repr(probe._material(envelope(),p)))
        for raw in (envelope(tenant_id="22222222-2222-4222-8222-222222222222"),
                    envelope(provider_account_id="99999"),envelope(purpose="PLATFORM_LICENSE"),
                    envelope(access_token="TEST-invalid"),envelope(version=True)):
            with self.assertRaises(probe.ProbeBlocked) as e:
                probe._material(raw,p)
            self.assertNotIn(TOKEN,str(e.exception))

    def test_nonlocal_forwarded_query_no_read(self):
        with patch.object(probe,"_enabled",return_value=True),patch.object(custody,"_read_credential") as r:
            for options in (dict(host="192.0.2.1"),dict(url=probe.ROUTE+"?x=1"),
                            dict(headers={"x-forwarded-for":"127.0.0.1"}),
                            dict(headers={"host":"api.example.invalid"})):
                self.assertEqual(self.call(**options).status_code,404)
            r.assert_not_called()

    def test_challenge_once_no_financial_authorization(self):
        def read(directory,uid,*,name=custody.CREDENTIAL_ID):
            return permit() if name==custody.IDENTITY_PERMIT_ID else envelope()
        with patch.object(probe,"_enabled",return_value=True),patch.object(probe.time,"time",return_value=NOW), \
             patch.object(custody,"_read_credential",side_effect=read) as r,patch.object(probe,"_identity_get") as get:
            self.assertEqual(self.call(nonce="b"*64).status_code,404)
            self.assertEqual(r.call_count,1)
            res=self.call()
            self.assertEqual(res.status_code,200)
            self.assertEqual(res.json(),{"identity_verified":True,"financial_authorization":False})
            self.assertEqual(self.call().status_code,404)
            get.assert_called_once()

    def test_failed_outcome_not_retried(self):
        with patch.object(probe,"_enabled",return_value=True),patch.object(probe.time,"time",return_value=NOW), \
             patch.object(custody,"_read_credential",side_effect=[permit(),envelope(),permit()]), \
             patch.object(probe,"_identity_get",side_effect=RuntimeError(TOKEN)) as get:
            res=self.call()
            self.assertEqual(res.status_code,503)
            self.assertNotIn(TOKEN,res.text)
            self.assertEqual(self.call().status_code,404)
            get.assert_called_once()

    def test_concurrent_single_consumption(self):
        def attempt(_):
            try:
                probe._consume()
                return True
            except probe.ProbeBlocked:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(attempt,range(32))),1)

    def test_fixed_get_and_response_boundaries(self):
        m=probe.IdentityMaterial("12345",TOKEN)
        for status,body,ok in ((200,b'{"id":12345,"site_id":"MLB"}',True),
                (302,b'{}',False),(401,b'{}',False),(200,b'{"id":9,"site_id":"MLB"}',False),
                (200,b'{"id":12345,"site_id":"MLA"}',False),(200,b'x'*65537,False),
                (200,b'{"id":12345,"id":12345,"site_id":"MLB"}',False)):
            with patch.object(probe,"_PrivateConnection") as cls:
                conn=cls.return_value
                response=conn.getresponse.return_value
                response.status=status
                response.read.return_value=body
                response.getheader.side_effect=lambda k,d="": "application/json" if k=="Content-Type" else d
                if ok: probe._identity_get(m)
                else:
                    with self.assertRaises(probe.ProbeBlocked): probe._identity_get(m)
                self.assertEqual(conn.request.call_args.args,("GET","/users/me"))
                self.assertEqual(conn.request.call_args.kwargs["headers"]["Host"],probe.UPSTREAM_HOST)
                conn.close.assert_called_once()

    def test_socket_missing_does_not_open_connection(self):
        with patch.object(probe,"_socket_precheck",side_effect=probe.ProbeBlocked), \
             patch.object(probe.socket,"socket") as sock:
            with self.assertRaises(probe.ProbeBlocked): probe._PrivateConnection().connect()
            sock.assert_not_called()

    def test_dynamic_peer_requires_matching_cgroup_and_uid(self):
        endpoint=(62200,1,2,1,3)
        with patch.object(probe.os,"geteuid",return_value=997), \
             patch.object(probe.Path,"read_text",return_value=probe.CADDY_CGROUP+"\n"):
            self.assertTrue(probe._peer_is_caddy(123,62200,endpoint))
            for pid,uid in ((123,0),(123,997),(123,62201),(1,62200)):
                self.assertFalse(probe._peer_is_caddy(pid,uid,endpoint))
        for value in ("0::/system.slice/other.service\n","0::/\n",
                      probe.CADDY_CGROUP+"/child\n"):
            with patch.object(probe.Path,"read_text",return_value=value):
                self.assertFalse(probe._peer_is_caddy(123,62200,endpoint))
        with patch.object(probe.Path,"read_text",side_effect=PermissionError):
            self.assertFalse(probe._peer_is_caddy(123,62200,endpoint))

    def test_socket_metadata_and_acl(self):
        import stat
        from types import SimpleNamespace
        def meta(mode,uid,gid,ino):
            return SimpleNamespace(st_mode=mode,st_uid=uid,st_gid=gid,
                                   st_dev=1,st_ino=ino)
        parent=meta(stat.S_IFDIR|0o755,0,0,1)
        directory=meta(stat.S_IFDIR|0o750,62200,987,2)
        endpoint=meta(stat.S_IFSOCK|0o660,62200,987,3)
        with patch.object(probe.os,"geteuid",return_value=997), \
             patch.object(probe.os,"getegid",return_value=987), \
             patch.object(probe.os,"listxattr",return_value=[]):
            with patch.object(probe.Path,"lstat",side_effect=[parent,directory,endpoint]):
                self.assertEqual(probe._socket_precheck(),(62200,1,2,1,3))
            for bad_dir,bad_socket in (
                (meta(stat.S_IFDIR|0o750,0,987,2),endpoint),
                (meta(stat.S_IFDIR|0o750,997,987,2),endpoint),
                (meta(stat.S_IFDIR|0o770,62200,987,2),endpoint),
                (directory,meta(stat.S_IFSOCK|0o660,62201,987,3)),
                (directory,meta(stat.S_IFSOCK|0o666,62200,987,3)),
                (directory,meta(stat.S_IFSOCK|0o660,62200,62200,3)),
                (directory,meta(stat.S_IFLNK|0o777,62200,987,3))):
                with patch.object(probe.Path,"lstat",side_effect=[parent,bad_dir,bad_socket]):
                    with self.assertRaises(probe.ProbeBlocked):
                        probe._socket_precheck()
            with patch.object(probe.Path,"lstat",side_effect=[parent,directory,endpoint]), \
                 patch.object(probe.os,"listxattr",return_value=["system.posix_acl_access"]):
                with self.assertRaises(probe.ProbeBlocked):
                    probe._socket_precheck()

    def test_untrusted_peer_closed(self):
        endpoint=(62200,1,2,1,3)
        with patch.object(probe,"_socket_precheck",return_value=endpoint), \
             patch.object(probe.socket,"socket") as sock, \
             patch.object(probe.struct,"unpack",return_value=(123,999,999)):
            with self.assertRaises(probe.ProbeBlocked): probe._PrivateConnection().connect()
            sock.return_value.close.assert_called_once()

    def test_connection_rechecks_endpoint_after_peer(self):
        endpoint=(62200,1,2,1,3)
        for second,ok in ((endpoint,True),((62200,1,2,1,4),False)):
            with patch.object(probe,"_socket_precheck",side_effect=[endpoint,second]), \
                 patch.object(probe.socket,"socket") as sock, \
                 patch.object(probe.struct,"unpack",return_value=(123,62200,62200)), \
                 patch.object(probe,"_peer_is_caddy",return_value=True):
                connection=probe._PrivateConnection()
                if ok:
                    connection.connect()
                    self.assertIs(connection.sock,sock.return_value)
                    connection.close()
                else:
                    with self.assertRaises(probe.ProbeBlocked):
                        connection.connect()
                    sock.return_value.close.assert_called_once()

class CandidateTests(unittest.TestCase):
    def base(self):
        return {"admin":{"disabled":True},"apps":{"http":{"servers":{"srv0":{
            "listen":["10.0.1.46:443"],"routes":[{"handle":[{"handler":"static_response"}]}]}}}}}

    def test_exact_semantic_delta(self):
        base=self.base()
        new=caddy.compose(base)
        server=new["apps"]["http"]["servers"].pop(caddy.SERVER)
        self.assertEqual(new,base)
        self.assertEqual(server["listen"],[caddy.LISTEN])
        self.assertNotIn("logs",server)
        match=server["routes"][0]["match"][0]
        self.assertEqual(match["method"],["GET"])
        self.assertEqual(match["path"],["/users/me"])
        self.assertEqual(match["expression"],"{http.request.uri} == '/users/me'")
        proxy=server["routes"][0]["handle"][0]
        self.assertEqual(proxy["upstreams"],[{"dial":"api.mercadolibre.com:443"}])
        self.assertEqual(proxy["rewrite"],{"method":"GET","uri":"/users/me?"})
        self.assertEqual(proxy["transport"]["tls"],{"server_name":"api.mercadolibre.com"})
        self.assertEqual(server["routes"][1]["handle"][0]["status_code"],404)

    def test_pinned_hash_and_gate_delta(self):
        base=json.dumps(self.base()).encode()
        old=caddy.digest(base)
        gate=("expected = '"+old+"'\n").encode()
        with patch.object(caddy,"BASE_CONFIG",old),patch.object(caddy,"BASE_GATE",caddy.digest(gate)):
            config,candidate=caddy.prepare(base,gate)
            self.assertEqual(candidate,gate.replace(old.encode(),caddy.digest(config).encode()))
            with self.assertRaises(ValueError): caddy.prepare(base+b" ",gate)
            with self.assertRaises(ValueError): caddy.prepare(base,gate+b" ")

    def test_wrong_existing_server_rejected(self):
        base=self.base()
        base["apps"]["http"]["servers"]["extra"]={}
        with self.assertRaises(ValueError): caddy.compose(base)

if __name__=="__main__":
    unittest.main()
