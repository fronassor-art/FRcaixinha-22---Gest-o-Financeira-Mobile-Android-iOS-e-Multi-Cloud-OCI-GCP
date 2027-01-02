"""R105C485: synthetic custody and kernel-peer boundary review, no request I/O."""
from dataclasses import replace
from datetime import date
from hashlib import sha256
import os
import socket
import stat
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID

from backend.app import r105c485_orders_custody_review as review
from backend.app.r105c382_systemd_mp import PreparedCredential, CREDENTIAL_DIR
from backend.app.mp_provider_account_contract import AccountPurpose, MercadoPagoAccountBinding
from backend.app.pix_automation_contract import PaymentObligation, ObligationKind, build_pix_command

T,C,M,O,OTHER = (UUID(int=i) for i in range(1,6))
TOKEN = "APP_USR-SYNTHETIC_NOT_REAL_485"
ENV = dict(ENVIRONMENT="staging",PRODUCTION="BLOCKED",PIX_REAL="OFF",
           PAGAMENTOS_REAIS="OFF",ATIVACAO_REAL="OFF",FR_FINANCE_REAL_PAYMENTS="OFF",
           FR_FINANCE_PIX_REAL="0",FR_FINANCE_REAL_USER_ACTIVATION="0",
           CREDENTIALS_DIRECTORY=CREDENTIAL_DIR)
ENDPOINT=(62200,1,2,1,3)

class CustodyTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,ENV,clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.binding=MercadoPagoAccountBinding(
            "2002",AccountPurpose.TENANT_FINANCIAL,T,True,True,"PRODUCAO",True)
        self.command=build_pix_command(PaymentObligation(
            T,C,M,O,ObligationKind.CONTRIBUTION,15000,0,date(2027,1,10),
            "contract-ci-485","2002","PRODUCAO"))
        self.args=dict(credential=PreparedCredential(T,"2002",TOKEN),command=self.command,
            official_tenant_id=T,binding=self.binding,registry=(self.binding,),
            expected_account_fingerprint=sha256(b"2002").hexdigest())

    def test_credential_scope_review_never_releases(self):
        with patch("backend.app.r105c382_systemd_mp._read_credential") as read:
            result=review.review_credential_scope(**self.args)
            read.assert_not_called()
        self.assertTrue(result.account_scope_verified)
        self.assertFalse(result.financial_authorization)
        self.assertFalse(result.network_authorized)
        self.assertNotIn(TOKEN,repr(result))

    def test_wrong_scope_fingerprint_consent_and_canonical_identity(self):
        inactive=replace(self.binding,oauth_consent_valid=False)
        for delta in (dict(official_tenant_id=OTHER),
                      dict(credential=PreparedCredential(OTHER,"2002",TOKEN)),
                      dict(credential=PreparedCredential(T,"9999",TOKEN)),
                      dict(credential=PreparedCredential(T,"2002","invalid")),
                      dict(expected_account_fingerprint="f"*64),
                      dict(binding=inactive,registry=(inactive,)),
                      dict(registry=(self.binding,self.binding)),
                      dict(command=replace(self.command,idempotency_key="pix_"+"f"*40)),
                      dict(command=build_pix_command(replace(self.command.obligation,
                                                           environment="HOMOLOGACAO")))):
            with self.subTest(delta=list(delta)),self.assertRaises(review.OrdersCustodyBlocked) as exc:
                review.review_credential_scope(**(self.args|delta))
            self.assertNotIn(TOKEN,str(exc.exception))

    def test_live_flags_block_both_boundaries_before_socket(self):
        for key,value in (("PIX_REAL","ON"),("PRODUCTION","ACTIVE"),("ENVIRONMENT","production")):
            with patch.dict(os.environ,{key:value}),patch.object(review.socket,"socket") as sock:
                with self.assertRaises(review.OrdersCustodyBlocked):
                    review.review_credential_scope(**self.args)
                with self.assertRaises(review.OrdersCustodyBlocked):
                    review.attest_orders_socket()
                sock.assert_not_called()

    def test_fixed_unix_socket_attestation_closes_without_writing(self):
        with patch.object(review.os,"geteuid",return_value=997), \
             patch.object(review,"_precheck",return_value=ENDPOINT), \
             patch.object(review,"_peer_is_caddy",return_value=True) as peer, \
             patch.object(review.socket,"socket") as factory:
            sock=factory.return_value
            sock.getsockopt.return_value=struct.pack("3i",123,62200,987)
            result=review.attest_orders_socket()
            factory.assert_called_once_with(socket.AF_UNIX,socket.SOCK_STREAM)
            sock.connect.assert_called_once_with("/run/frfinance-mp-identity/orders.sock")
            peer.assert_called_once_with(123,62200,ENDPOINT)
            sock.close.assert_called_once()
            sock.send.assert_not_called()
            sock.sendall.assert_not_called()
            self.assertTrue(result.unix_peer_verified)
            self.assertFalse(result.request_sent)
            self.assertFalse(result.financial_authorization)

    def test_wrong_peer_and_inode_change_close_without_writing(self):
        for peer_ok,second in ((False,ENDPOINT),(True,(62200,1,2,1,4))):
            with patch.object(review.os,"geteuid",return_value=997), \
                 patch.object(review,"_precheck",side_effect=[ENDPOINT,second]), \
                 patch.object(review,"_peer_is_caddy",return_value=peer_ok), \
                 patch.object(review.socket,"socket") as factory:
                sock=factory.return_value
                sock.getsockopt.return_value=struct.pack("3i",123,62200,987)
                with self.assertRaises(review.OrdersCustodyBlocked):
                    review.attest_orders_socket()
                sock.close.assert_called_once()
                sock.sendall.assert_not_called()

    def test_missing_or_unsafe_path_denied_before_connect(self):
        def info(mode,uid,gid,ino):
            return SimpleNamespace(st_mode=mode,st_uid=uid,st_gid=gid,st_dev=1,st_ino=ino)
        parent=info(stat.S_IFDIR|0o755,0,0,1)
        directory=info(stat.S_IFDIR|0o750,62200,987,2)
        endpoint=info(stat.S_IFSOCK|0o660,62200,987,3)
        with patch.object(review.os,"geteuid",return_value=997), \
             patch.object(review.os,"getegid",return_value=987), \
             patch.object(review.os,"listxattr",return_value=[]), \
             patch.object(review.socket,"socket") as factory:
            with patch.object(review.Path,"lstat",side_effect=[parent,directory,endpoint]):
                self.assertEqual(review._precheck(),ENDPOINT)
            for bad in (info(stat.S_IFLNK|0o777,62200,987,3),
                        info(stat.S_IFSOCK|0o666,62200,987,3),
                        info(stat.S_IFSOCK|0o660,62201,987,3)):
                with patch.object(review.Path,"lstat",side_effect=[parent,directory,bad]):
                    with self.assertRaises(review.OrdersCustodyBlocked):
                        review.attest_orders_socket()
            with patch.object(review.Path,"lstat",side_effect=FileNotFoundError):
                with self.assertRaises(review.OrdersCustodyBlocked):
                    review.attest_orders_socket()
            with patch.object(review.Path,"lstat",side_effect=[parent,directory,endpoint]), \
                 patch.object(review.os,"listxattr",return_value=["system.posix_acl_access"]):
                with self.assertRaises(review.OrdersCustodyBlocked):
                    review.attest_orders_socket()
            factory.assert_not_called()

    def test_ci_root_wrong_credential_directory_never_connect(self):
        for delta,uid in (({"ENVIRONMENT":"ci","FRCAIXINHA_CI_ISOLATED":"1"},997),
                          ({},0),({"CREDENTIALS_DIRECTORY":"/tmp"},997)):
            with patch.dict(os.environ,delta),patch.object(review.os,"geteuid",return_value=uid), \
                 patch.object(review.socket,"socket") as factory:
                with self.assertRaises(review.OrdersCustodyBlocked):
                    review.attest_orders_socket()
                factory.assert_not_called()

if __name__=="__main__":
    unittest.main()
