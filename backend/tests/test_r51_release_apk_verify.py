"""R51 negative and positive fixtures; no fixture is a real signed APK."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import frfinance_r51_release_apk_verify as r

HEAD = "a" * 40
VERSION = 4000240
CERT = "b" * 64
BADGING = "package: name='com.frcaixinha.app' versionCode='4000240' versionName='1.0.4000240'\n"
SIGNING = ("Verified using v2 scheme (APK Signature Scheme v2): true\n"
           "Number of signers: 1\nSigner #1 certificate SHA-256 digest: " + CERT + "\n")


class ReleaseArtifact(unittest.TestCase):
    def test_metadata_positive(self):
        r.inputs(HEAD, VERSION, CERT)
        r.check_metadata(BADGING, SIGNING, VERSION, CERT)
        r.check_metadata(BADGING, SIGNING.replace("Signer #1", "Signer:"), VERSION, CERT)

    def test_scheme_qualified_signer_from_build_tools(self):
        report = SIGNING.replace("Signer #1", "V2 Signer:")
        r.check_metadata(BADGING, report, VERSION, CERT)
        r.check_metadata(BADGING, report + "V3 Signer: certificate SHA-256 digest: " + CERT + "\n", VERSION, CERT)

    def test_scheme_qualified_signer_mismatch_and_ambiguity(self):
        report = SIGNING.replace("Signer #1", "V2 Signer:")
        line = report.splitlines()[-1] + "\n"
        cases = [
            report.replace(CERT, "c" * 64),
            report + line,
            report + "V3 Signer: certificate SHA-256 digest: " + "c" * 64 + "\n",
            report.replace("V2 Signer:", "V3 Signer:"),
            report + SIGNING.splitlines()[-1] + "\n",
            report.replace("V2 Signer:", "V2 Signer #2:"),
            report + "V3 Signer: certificate SHA-256 digest: invalid\n",
        ]
        for bad in cases:
            with self.subTest(report=bad):
                with self.assertRaisesRegex(ValueError, "CERT_MISMATCH"):
                    r.check_metadata(BADGING, bad, VERSION, CERT)

    def termux_report(self):
        return ("Verified using v2 scheme (APK Signature Scheme v2): true\n"
                "Verified using v3 scheme (APK Signature Scheme v3): true\n"
                "Verified using v3.1 scheme (APK Signature Scheme v3.1): false\n"
                "Number of signers: 1\nV3.0 Signer: certificate SHA-256 digest: " + CERT + "\n")

    def test_termux_v30_with_independent_v2(self):
        for legacy in [SIGNING, SIGNING.replace("Signer #1", "V2 Signer:")]:
            r.check_metadata(BADGING, self.termux_report(), VERSION, CERT, v2_signing=legacy)

    def test_termux_v30_rejects_missing_wrong_or_ambiguous_v2(self):
        for bad in [None, "", SIGNING.replace(CERT, "c" * 64),
                    SIGNING.replace("Signer #1", "V3.0 Signer:"),
                    SIGNING.replace("true", "false"), SIGNING.replace("signers: 1", "signers: 2"),
                    SIGNING + SIGNING.splitlines()[-1] + "\n",
                    SIGNING + "Verified using v3 scheme (APK Signature Scheme v3): true\n"]:
            with self.subTest(v2=bad):
                with self.assertRaises(ValueError):
                    r.check_metadata(BADGING, self.termux_report(), VERSION, CERT, v2_signing=bad)

    def test_termux_v30_rejects_wrong_full_report(self):
        report = self.termux_report()
        for bad in [report.replace(CERT, "c" * 64), report.replace("V3.0", "V3.9"),
                    report.replace("v3): true", "v3): false"),
                    report.replace("v3.1): false", "v3.1): true"),
                    report.replace("signers: 1", "signers: 2"),
                    report + report.splitlines()[-1] + "\n",
                    report + SIGNING.splitlines()[-1] + "\n",
                    report.replace("v2): true", "v2): false")]:
            with self.subTest(report=bad):
                with self.assertRaises(ValueError):
                    r.check_metadata(BADGING, bad, VERSION, CERT, v2_signing=SIGNING)

    def test_termux_verify_invokes_v2_platform_range(self):
        apk = self.asset()
        with patch.object(r.subprocess, "check_output", side_effect=[
                BADGING, self.termux_report(), SIGNING]) as run:
            result = r.verify(apk, HEAD, VERSION, CERT, "aapt", "apksigner")
        self.assertEqual(run.call_count, 3)
        self.assertEqual(run.call_args_list[2].args[0],
                         ["apksigner", "verify", "--verbose", "--print-certs",
                          "--min-sdk-version", "24", "--max-sdk-version", "27", str(apk)])
        self.assertEqual(result["distribution"], "NOT_AUTHORIZED")
        self.assertEqual(result["certificate_sha256"], CERT)

    def test_termux_verify_rejects_failed_second_probe(self):
        apk = self.asset()
        with patch.object(r.subprocess, "check_output", side_effect=[
                BADGING, self.termux_report(), r.subprocess.CalledProcessError(1, "apksigner")]):
            with self.assertRaises(r.subprocess.CalledProcessError):
                r.verify(apk, HEAD, VERSION, CERT, "aapt", "apksigner")

    def test_debug_package(self):
        with self.assertRaisesRegex(ValueError, "PACKAGE_OR_VERSION"):
            r.check_metadata(BADGING.replace("com.frcaixinha.app", "com.frcaixinha.app.aistudio"),
                             SIGNING, VERSION, CERT)

    def test_debuggable(self):
        with self.assertRaisesRegex(ValueError, "DEBUGGABLE"):
            r.check_metadata(BADGING + "application-debuggable\n", SIGNING, VERSION, CERT)

    def test_version_and_name(self):
        for bad in [BADGING.replace("4000240", "4000239"), BADGING.replace("1.0.", "2.0.")]:
            with self.assertRaisesRegex(ValueError, "PACKAGE_OR_VERSION"):
                r.check_metadata(bad, SIGNING, VERSION, CERT)

    def test_debug_cert_and_wrong_cert(self):
        with self.assertRaisesRegex(ValueError, "CERT_PIN"):
            r.inputs(HEAD, VERSION, r.DEBUG_CERT)
        with self.assertRaisesRegex(ValueError, "CERT_MISMATCH"):
            r.check_metadata(BADGING, SIGNING.replace(CERT, "c" * 64), VERSION, CERT)

    def test_signature_count_and_scheme(self):
        for old, new in [("true", "false"), ("signers: 1", "signers: 2")]:
            with self.assertRaises(ValueError):
                r.check_metadata(BADGING, SIGNING.replace(old, new), VERSION, CERT)
        with self.assertRaisesRegex(ValueError, "CERT_MISMATCH"):
            r.check_metadata(BADGING, SIGNING + SIGNING.splitlines()[-1] + "\n", VERSION, CERT)

    def asset(self, *, config=None, marker=None, js=None, duplicate=False, omit=False):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name) / "fixture.apk"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr(r.CONFIG, json.dumps(config if config is not None else {
                "appId": r.PACKAGE, "appName": "FR Finance",
                "server": {"androidScheme": "https", "cleartext": False}}))
            if not omit:
                z.writestr(r.MARKER, json.dumps(marker if marker is not None else r.marker(HEAD, VERSION)))
            z.writestr("assets/public/assets/index.js", js if js is not None else r.ORIGIN + HEAD[:7])
            if duplicate:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    z.writestr(r.MARKER, "{}")
        return p

    def test_assets_positive(self):
        r.check_assets(self.asset(), HEAD, VERSION)

    def test_missing_marker_and_duplicate(self):
        for p in [self.asset(omit=True), self.asset(duplicate=True)]:
            with self.assertRaises(ValueError):
                r.check_assets(p, HEAD, VERSION)

    def test_stale_source_and_unblocked_marker(self):
        for change in [{"source_sha": "d" * 40}, {"production": "ON"}, {"version_code": VERSION - 1}]:
            with self.assertRaisesRegex(ValueError, "BUILD_MARKER"):
                r.check_assets(self.asset(marker={**r.marker(HEAD, VERSION), **change}), HEAD, VERSION)

    def test_config_cleartext_and_remote_webview(self):
        for server in [{"androidScheme": "http", "cleartext": True},
                       {"androidScheme": "https", "cleartext": False, "url": r.ORIGIN}]:
            with self.assertRaisesRegex(ValueError, "CAPACITOR_CONFIG"):
                r.check_assets(self.asset(config={"appId": r.PACKAGE, "appName": "FR Finance",
                    "server": server}), HEAD, VERSION)

    def test_bundle_local_wrong_origin_and_wrong_build(self):
        for js in [r.ORIGIN + HEAD[:7] + "http://127.0.0.1:8000",
                   "https://other.example" + HEAD[:7], r.ORIGIN + "ddddddd"]:
            with self.assertRaises(ValueError):
                r.check_assets(self.asset(js=js), HEAD, VERSION)


if __name__ == "__main__":
    unittest.main()
