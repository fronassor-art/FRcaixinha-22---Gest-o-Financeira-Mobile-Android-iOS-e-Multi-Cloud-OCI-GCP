"""R105C382-C tests: synthetic credential only, no service or network."""
import asyncio
from dataclasses import replace
import json
import os
import struct
import stat
import errno
from types import SimpleNamespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

import httpx
from backend.app import r105c382_systemd_mp as candidate
from backend.app.mp_provider_account_contract import AccountPurpose, MercadoPagoAccountBinding

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
TOKEN = "APP_USR-SYNTHETIC_NOT_A_REAL_TOKEN_0123"
BINDING = MercadoPagoAccountBinding("12345", AccountPurpose.TENANT_FINANCIAL,
    TENANT, True, True, "PRODUCAO", True)
ENV = dict(ENVIRONMENT="staging", PRODUCTION="BLOCKED", PIX_REAL="OFF",
    PAGAMENTOS_REAIS="OFF", ATIVACAO_REAL="OFF",
    FR_FINANCE_REAL_PAYMENTS="OFF", FR_FINANCE_PIX_REAL="0",
    FR_FINANCE_REAL_USER_ACTIVATION="0", CREDENTIALS_DIRECTORY=candidate.CREDENTIAL_DIR)


def envelope(**changes):
    obj = dict(version=1, purpose="TENANT_FINANCIAL", tenant_id=str(TENANT),
               provider_account_id="12345", access_token=TOKEN)
    obj.update(changes)
    return json.dumps(obj).encode()


class Custody(unittest.TestCase):
    def prepare(self, **changes):
        args = dict(official_tenant_id=TENANT, binding=BINDING, registry=(BINDING,),
                    current_role="TENANT_ADMIN", active_tenant_id=TENANT)
        args.update(changes)
        return candidate.prepare_credential(**args)

    def test_server_scope_and_redaction(self):
        with patch.dict(os.environ, ENV, clear=True), patch.object(os, "geteuid", return_value=123), \
             patch.object(candidate, "_read_credential", return_value=envelope()) as reader:
            cred = self.prepare()
            self.assertEqual(cred.tenant_id, TENANT)
            self.assertNotIn(TOKEN, repr(cred))
            reader.assert_called_once_with(candidate.CREDENTIAL_DIR, 123)

    def test_no_read_for_wrong_role_tenant_registry_or_consent(self):
        cases = [dict(current_role="MASTER"), dict(current_role="TENANT_MEMBER"),
                 dict(active_tenant_id=OTHER), dict(official_tenant_id=OTHER),
                 dict(registry=()), dict(registry=(BINDING, BINDING)),
                 dict(binding=replace(BINDING, oauth_consent_valid=False)),
                 dict(binding=replace(BINDING, verified_owner=False)),
                 dict(binding=replace(BINDING, connection_active=False)),
                 dict(binding=replace(BINDING, environment="HOMOLOGACAO")),
                 dict(binding=replace(BINDING, purpose=AccountPurpose.PLATFORM_LICENSE, tenant_id=None))]
        with patch.dict(os.environ, ENV, clear=True), patch.object(os, "geteuid", return_value=123), \
             patch.object(candidate, "_read_credential") as reader:
            for args in cases:
                with self.subTest(args=args), self.assertRaises(candidate.CredentialBoundaryBlocked):
                    self.prepare(**args)
            reader.assert_not_called()

    def test_no_read_for_unsafe_environment(self):
        for key, value in (("PIX_REAL","ON"), ("PAGAMENTOS_REAIS","ON"),
                           ("ATIVACAO_REAL","ON"), ("ENVIRONMENT","production"),
                           ("PRODUCTION","ACTIVE"), ("FR_FINANCE_REAL_PAYMENTS","ON"),
                           ("FR_FINANCE_PIX_REAL","1"), ("FR_FINANCE_REAL_USER_ACTIVATION","1"),
                           ("FRCAIXINHA_TEST_AUTH","1"), ("CREDENTIALS_DIRECTORY","/tmp")):
            with self.subTest(key=key), patch.dict(os.environ, {**ENV,key:value}, clear=True), \
                 patch.object(os,"geteuid",return_value=123), patch.object(candidate,"_read_credential") as reader:
                with self.assertRaises(candidate.CredentialBoundaryBlocked):
                    self.prepare()
                reader.assert_not_called()
        with patch.dict(os.environ, ENV, clear=True), patch.object(os,"geteuid",return_value=0), \
             patch.object(candidate,"_read_credential") as reader:
            with self.assertRaises(candidate.CredentialBoundaryBlocked):
                self.prepare()
            reader.assert_not_called()

    def test_malformed_or_cross_scope_credential(self):
        bad = [b"invalid", envelope(version=True), envelope(tenant_id=str(OTHER)),
               envelope(purpose="PLATFORM_LICENSE"), envelope(provider_account_id="54321"),
               envelope(access_token="TEST-invalid"), envelope(access_token=TOKEN+"\n"),
               envelope(extra="unexpected"), envelope().replace(b'"version": 1', b'"version": 1, "version": 1')]
        for raw in bad:
            with self.subTest(), self.assertRaises(candidate.CredentialBoundaryBlocked) as error:
                candidate._decode(raw, official_tenant_id=TENANT,binding=BINDING)
            self.assertNotIn(TOKEN, str(error.exception))

    def test_filesystem_descriptor_and_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/candidate.CREDENTIAL_ID
            p.write_bytes(envelope())
            p.chmod(0o400)
            self.assertEqual(candidate._read_credential(tmp,os.geteuid()),envelope())
            for mode in (0o600,0o444,0o440):
                p.chmod(mode)
                with self.assertRaises(candidate.CredentialBoundaryBlocked):
                    candidate._read_credential(tmp,os.geteuid())
            p.chmod(0o400)
            os.chmod(tmp,0o755)
            try:
                with self.assertRaises(candidate.CredentialBoundaryBlocked):
                    candidate._read_credential(tmp,os.geteuid())
            finally:
                os.chmod(tmp,0o700)
            link=Path(tmp)/"hardlink"
            os.link(p,link)
            with self.assertRaises(candidate.CredentialBoundaryBlocked):
                candidate._read_credential(tmp,os.geteuid())
            p.unlink()
            p.symlink_to(link)
            with self.assertRaises(candidate.CredentialBoundaryBlocked):
                candidate._read_credential(tmp,os.geteuid())

    def test_systemd_exact_named_uid_acl(self):
        uid=997
        undef=0xffffffff
        for directory,rights,mode in ((True,5,0o550),(False,4,0o440)):
            info=SimpleNamespace(st_mode=(stat.S_IFDIR if directory else stat.S_IFREG)|mode,
                                 st_uid=0,st_gid=0,st_nlink=2 if directory else 1)
            entries=[(1,rights,undef),(2,rights,uid),(4,0,undef),
                     (16,rights,undef),(32,0,undef)]
            expected=struct.pack("<I",2)+b"".join(struct.pack("<HHI",*e) for e in entries)
            def xattr(fd,name):
                if name=="system.posix_acl_access":
                    return expected
                raise OSError(errno.ENODATA,"absent")
            with patch.object(os,"geteuid",return_value=uid), \
                 patch.object(os,"fstatvfs",return_value=SimpleNamespace(f_flag=os.ST_RDONLY)), \
                 patch.object(os,"getxattr",side_effect=xattr):
                self.assertTrue(candidate._access_ok(9,info,uid,directory=directory,systemd_path=True))
                self.assertFalse(candidate._access_ok(9,info,uid,directory=directory,systemd_path=False))

    def test_systemd_acl_denies_broader_or_malformed_permissions(self):
        uid=997
        undef=0xffffffff
        info=SimpleNamespace(st_mode=stat.S_IFREG|0o440,st_uid=0,st_gid=0,st_nlink=1)
        exact=[(1,4,undef),(2,4,uid),(4,0,undef),(16,4,undef),(32,0,undef)]
        variants=[
            exact[:1]+[(2,4,998)]+exact[2:],
            exact[:2]+[(4,4,undef)]+exact[3:],
            exact[:2]+[(8,4,123)]+exact[2:],
            exact[:2]+[(2,4,998)]+exact[2:],
            exact[:-1]+[(32,4,undef)],
            exact[:1]+[(2,6,uid)]+exact[2:],
            exact[:3]+[(16,6,undef)]+exact[4:],
            exact[:-1],
        ]
        with patch.object(os,"geteuid",return_value=uid), \
             patch.object(os,"fstatvfs",return_value=SimpleNamespace(f_flag=os.ST_RDONLY)):
            for entries in variants:
                acl=struct.pack("<I",2)+b"".join(struct.pack("<HHI",*e) for e in entries)
                with patch.object(os,"getxattr",return_value=acl):
                    self.assertFalse(candidate._systemd_acl_ok(9,info,uid,directory=False))
            raw=struct.pack("<I",2)+b"".join(struct.pack("<HHI",*e) for e in exact)
            for bad in (raw+b"x",struct.pack("<I",3)+raw[4:],b""):
                with patch.object(os,"getxattr",return_value=bad):
                    self.assertFalse(candidate._systemd_acl_ok(9,info,uid,directory=False))
            with patch.object(os,"getxattr",side_effect=OSError(errno.ENODATA,"absent")):
                self.assertFalse(candidate._systemd_acl_ok(9,info,uid,directory=False))
            with patch.object(os,"getxattr",return_value=raw), \
                 patch.object(os,"fstatvfs",return_value=SimpleNamespace(f_flag=0)):
                self.assertFalse(candidate._systemd_acl_ok(9,info,uid,directory=False))
            with patch.object(os,"getxattr",return_value=raw):
                for change in (dict(st_uid=uid),dict(st_gid=123),dict(st_nlink=2),
                               dict(st_mode=stat.S_IFREG|0o444)):
                    bad=SimpleNamespace(**(vars(info)|change))
                    self.assertFalse(candidate._systemd_acl_ok(9,bad,uid,directory=False))

    def test_systemd_directory_rejects_default_acl(self):
        uid=997
        undef=0xffffffff
        info=SimpleNamespace(st_mode=stat.S_IFDIR|0o550,st_uid=0,st_gid=0,st_nlink=2)
        raw=struct.pack("<I",2)+b"".join(struct.pack("<HHI",*e) for e in
            [(1,5,undef),(2,5,uid),(4,0,undef),(16,5,undef),(32,0,undef)])
        with patch.object(os,"geteuid",return_value=uid), \
             patch.object(os,"fstatvfs",return_value=SimpleNamespace(f_flag=os.ST_RDONLY)), \
             patch.object(os,"getxattr",return_value=raw):
            self.assertFalse(candidate._systemd_acl_ok(9,info,uid,directory=True))

    def test_missing_empty_oversized_and_fifo(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/candidate.CREDENTIAL_ID
            with self.assertRaises(candidate.CredentialBoundaryBlocked):
                candidate._read_credential(tmp,os.geteuid())
            for contents in (b"",b"x"*8193):
                p.write_bytes(contents)
                p.chmod(0o400)
                with self.assertRaises(candidate.CredentialBoundaryBlocked):
                    candidate._read_credential(tmp,os.geteuid())
                p.unlink()
            os.mkfifo(p,0o400)
            with self.assertRaises(candidate.CredentialBoundaryBlocked):
                candidate._read_credential(tmp,os.geteuid())


class Identity(unittest.TestCase):
    def setUp(self):
        self.cred=candidate.PreparedCredential(TENANT,"12345",TOKEN)

    def run_probe(self, transport):
        return asyncio.run(candidate.verify_identity_simulated(credential=self.cred,transport=transport))

    def test_exact_request_and_response(self):
        def handler(req):
            self.assertEqual(req.method,"GET")
            self.assertEqual(str(req.url),candidate.IDENTITY_URL)
            self.assertEqual(req.headers["Authorization"],"Bearer "+TOKEN)
            return httpx.Response(200,json={"id":12345,"site_id":"MLB"})
        self.assertTrue(self.run_probe(httpx.MockTransport(handler)))

    def test_no_real_transport(self):
        for transport in (None,httpx.AsyncHTTPTransport()):
            with self.assertRaises(candidate.CredentialBoundaryBlocked):
                self.run_probe(transport)

    def test_mismatch_unauthorized_redirect_large_duplicate(self):
        responses=[httpx.Response(200,json={"id":54321,"site_id":"MLB"}),
                   httpx.Response(200,json={"id":12345,"site_id":"MLA"}),
                   httpx.Response(401), httpx.Response(302,headers={"Location":"https://example.invalid"}),
                   httpx.Response(200,content=b"x"*65537),
                   httpx.Response(200,content=b'{"id":12345,"id":12345,"site_id":"MLB"}')]
        for response in responses:
            calls=[]
            def handler(req):
                calls.append(req)
                return response
            with self.subTest(status=response.status_code), self.assertRaises(candidate.CredentialBoundaryBlocked):
                self.run_probe(httpx.MockTransport(handler))
            self.assertEqual(len(calls),1)

    def test_exception_redacted(self):
        def handler(req):
            raise RuntimeError(TOKEN)
        with self.assertRaises(candidate.CredentialBoundaryBlocked) as error:
            self.run_probe(httpx.MockTransport(handler))
        self.assertNotIn(TOKEN,str(error.exception))


if __name__ == "__main__":
    unittest.main()
