import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r76_https_ci as r

class Guards(unittest.TestCase):
    def test_health_requires_exact_body_and_filtered_single_request(self):
        body=json.dumps({"status":"ONLINE","app":"FR Finance","framework":"FastAPI (Python)",
            "database_backend":"PostgreSQL com Row-Level Security (RLS)",
            "database_configured":True,"environment":"sandbox-development"}).encode()
        calls=[("GET","/api/health",{b"host"})]
        headers={"cache-control":"no-store"}
        r.check_health(200,headers,body,calls)
        for status,h,b,c in ((201,headers,body,calls),
            (200,{},body,calls),(200,dict(headers,**{"set-cookie":"x"}),body,calls),
            (200,headers,body,calls*2),(200,headers,body,[("GET","/api/health",{b"authorization"})]),
            (200,headers,b"{}",calls)):
            with self.assertRaises(RuntimeError):r.check_health(status,h,b,c)

    def test_denied_requires_no_second_upstream_call(self):
        calls=[("GET","/api/health",set())]
        for status in (400,403,404,405,421):r.check_denied(status,calls)
        for status in (200,302,500):
            with self.assertRaises(RuntimeError):r.check_denied(status,calls)
        with self.assertRaises(RuntimeError):r.check_denied(404,calls*2)

    def test_ci_rejects_regular_runtime(self):
        with patch.dict(r.os.environ,{},clear=True):
            with self.assertRaisesRegex(RuntimeError,"R76_CI_ONLY"):r.ci_scope("other")
        with patch.dict(r.os.environ,{"GITHUB_ACTIONS":"true"},clear=True),patch.object(r.os,"geteuid",return_value=0):
            with self.assertRaisesRegex(RuntimeError,"R76_CI_ONLY"):r.ci_scope("other")

    def test_tls_negative_acceptance_is_failure(self):
        import ssl
        with patch.object(r,"handshake",side_effect=ssl.SSLError("synthetic")):
            r.tls_negatives(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
        with patch.object(r,"handshake",return_value=None):
            with self.assertRaisesRegex(RuntimeError,"R76_TLS_NEGATIVE_ACCEPTED"):
                r.tls_negatives(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))

if __name__=="__main__":unittest.main()
