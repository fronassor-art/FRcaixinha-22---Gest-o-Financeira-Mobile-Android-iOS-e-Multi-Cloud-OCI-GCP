import asyncio
import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock,Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import runtime_role_boundary as r
D="postgresql://frc_ai_app:fixture@127.0.0.1:5433/frcaixinha_aistudio_dev"
ENV={"FRCAIXINHA_TERMUX_LOCAL_API":"1"}
def good():return dict.fromkeys(r.FIELDS,True)
class Metadata(unittest.TestCase):
    def test_good(self):self.assertTrue(r.validate(good()))
    def test_missing(self):
        with self.assertRaises(r.RuntimeRoleBlocked):r.validate(None)
    def test_every_field(self):
        for k in r.FIELDS:
            with self.subTest(k=k):
                v=good();v[k]=False
                with self.assertRaisesRegex(r.RuntimeRoleBlocked,"R18_"+k.upper()):r.validate(v)
    def test_strict_bool(self):
        v=good();v["membership_ok"]=1
        with self.assertRaises(r.RuntimeRoleBlocked):r.validate(v)
    def test_scope(self):
        self.assertEqual(r.scope(D,"frc_ai_app",ENV),("frc_ai_app","frcaixinha_app_role","frcaixinha_aistudio_dev",5433))
    def test_owner(self):
        with self.assertRaises(r.RuntimeRoleBlocked):r.scope(D.replace("frc_ai_app","frc_ai_owner"),"frc_ai_app",ENV)
    def test_role_swap(self):
        with self.assertRaises(r.RuntimeRoleBlocked):r.scope(D,"frc_ai_auth",ENV)
    def test_wrong_db(self):
        with self.assertRaises(r.RuntimeRoleBlocked):r.scope(D.replace("frcaixinha_aistudio_dev","other"),"frc_ai_app",ENV)
    def test_wrong_host(self):
        with self.assertRaises(r.RuntimeRoleBlocked):r.scope(D.replace("127.0.0.1","other"),"frc_ai_app",ENV)
    def test_production_scope(self):
        self.assertEqual(r.scope("postgresql://frc_ai_app:fixture@db.example.org:5432/fr_prod?sslmode=verify-full","frc_ai_app",{"ENVIRONMENT":"production"})[-2:],("fr_prod",5432))
    def test_production_no_tls(self):
        with self.assertRaises(r.RuntimeRoleBlocked):r.scope("postgresql://frc_ai_app:fixture@db.example.org:5432/fr_prod","frc_ai_app",{"ENVIRONMENT":"production"})
    def test_query_override(self):
        for extra in ("?user=frc_ai_owner","?host=other","?sslmode=disable&sslmode=prefer","?options=-c%20role=frc_ai_owner"):
            with self.subTest(extra=extra),self.assertRaises(r.RuntimeRoleBlocked):r.scope(D+extra,"frc_ai_app",ENV)
    def test_staging_tls(self):
        with self.assertRaises(r.RuntimeRoleBlocked):r.scope(D,"frc_ai_app",{"ENVIRONMENT":"staging"})
        self.assertEqual(r.scope(D+"?sslmode=verify-full","frc_ai_app",{"ENVIRONMENT":"staging"})[-1],5433)
    def test_modes(self):
        self.assertTrue(r.required({"ENVIRONMENT":"staging"}))
        self.assertTrue(r.required({"ENVIRONMENT":"production"}))
        self.assertFalse(r.required({"ENVIRONMENT":"development"}))
class Connections(unittest.IsolatedAsyncioTestCase):
    def conn(self,row):
        c=Mock();c.fetchrow=AsyncMock(return_value=row);return c
    async def test_auth_good(self):
        c=self.conn(good());connector=AsyncMock(return_value=c)
        a=D.replace("frc_ai_app","frc_ai_auth")
        self.assertIs(await r.connect(connector,a,"frc_ai_auth",ENV,timeout=5),c)
        self.assertEqual(c.fetchrow.await_args.args[1:3],("frc_ai_auth","frcaixinha_auth_role"))
        c.terminate.assert_not_called()
    async def test_auth_bad_terminates(self):
        v=good();v["attributes_ok"]=False;c=self.conn(v)
        with self.assertRaises(r.RuntimeRoleBlocked):
            await r.connect(AsyncMock(return_value=c),D.replace("frc_ai_app","frc_ai_verifier"),"frc_ai_verifier",ENV)
        c.terminate.assert_called_once()
    async def test_no_connection_wrong_role(self):
        connector=AsyncMock()
        with self.assertRaises(r.RuntimeRoleBlocked):await r.connect(connector,D,"frc_ai_auth",ENV)
        connector.assert_not_awaited()
    async def test_query_failure_sanitized(self):
        c=self.conn(good());c.fetchrow.side_effect=ValueError("private")
        with self.assertRaisesRegex(r.RuntimeRoleBlocked,"^R18_METADATA_UNAVAILABLE$"):
            await r.connect(AsyncMock(return_value=c),D,"frc_ai_app",ENV)
        c.terminate.assert_called_once()
    async def test_cancellation(self):
        c=self.conn(good());c.fetchrow.side_effect=asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):await r.connect(AsyncMock(return_value=c),D,"frc_ai_app",ENV)
        c.terminate.assert_called_once()
    async def test_checkout_drift(self):
        c=self.conn(good());callbacks=r.pool_callbacks(D,ENV)
        await callbacks["init"](c);await callbacks["setup"](c)
        v=good();v["membership_ok"]=False;c.fetchrow.return_value=v
        with self.assertRaises(r.RuntimeRoleBlocked):await callbacks["setup"](c)
        self.assertEqual(c.fetchrow.await_count,3)
    async def test_disposable_generic_unchanged(self):
        c=self.conn(None)
        self.assertEqual(r.pool_callbacks(D,{}),{})
        self.assertIs(await r.connect(AsyncMock(return_value=c),D,"frc_ai_app",{}),c)
        c.fetchrow.assert_not_awaited()
if __name__=="__main__":unittest.main()
