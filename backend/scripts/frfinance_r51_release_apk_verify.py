#!/usr/bin/env python3
"""R51: verify a release APK, not its production readiness or runtime provenance."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import zipfile

PACKAGE = "com.frcaixinha.app"
ORIGIN = "https://api.frfinance.com.br"
DEBUG_CERT = "ab003bfd9a496e211370ff4dfcc5044ec19e1151b69ad488d7ec1b0f34ce31c7"
MARKER = "assets/public/fr-finance-release-build.json"
CONFIG = "assets/capacitor.config.json"
MAX_ENTRY = 32 * 1024 * 1024
MAX_ASSETS = 128 * 1024 * 1024


def require(ok, reason):
    if not ok:
        raise ValueError("R51_" + reason)


def inputs(head, version, cert):
    require(isinstance(head, str) and re.fullmatch("[0-9a-f]{40}", head), "HEAD")
    require(type(version) is int and 3911027 < version <= 2100000000, "VERSION")
    require(isinstance(cert, str) and re.fullmatch("[0-9a-f]{64}", cert)
            and cert != DEBUG_CERT, "CERT_PIN")


def marker(head, version):
    return {"source_sha": head, "version_code": version,
            "api_origin": ORIGIN, "production": "BLOCKED"}


def check_metadata(badging, signing, version, cert, *, v2_signing=None):
    rows = [line for line in badging.splitlines() if line.startswith("package: ")]
    require(len(rows) == 1, "PACKAGE_METADATA")
    m = re.match(r"package: name='([^']+)' versionCode='([0-9]+)' versionName='([^']+)'(?: |$)", rows[0])
    require(m is not None and m.groups() == (PACKAGE, str(version), "1.0." + str(version)),
            "PACKAGE_OR_VERSION")
    require(not any(line.startswith("application-debuggable") for line in badging.splitlines()),
            "DEBUGGABLE")
    require("Verified using v2 scheme (APK Signature Scheme v2): true" in signing.splitlines(),
            "V2_SIGNATURE")
    require([line for line in signing.splitlines() if line.startswith("Number of signers:")] ==
            ["Number of signers: 1"], "SIGNER_COUNT")
    # New build-tools report scheme-qualified signers (e.g. "V2 Signer:").
    # Keep legacy output support, but reject mixed formats, repeated scheme
    # rows, malformed certificate lines and any differing certificate.
    rows = [line for line in signing.splitlines()
            if "certificate SHA-256 digest:" in line]
    # Termux apksigner may expose only the V3.0 signer in the full report.
    # Accept that exact shape only with a second, independently verified v2
    # report for APIs 24-27 (before v3 existed). Never infer the v2 identity.
    if len(rows) == 1 and rows[0].startswith("V3.0 Signer:"):
        m = re.fullmatch(r"V3\.0 Signer: certificate SHA-256 digest:[ \t]*([0-9a-fA-F]{64})[ \t]*", rows[0])
        require(m is not None and m.group(1).lower() == cert, "CERT_MISMATCH")
        require(signing.splitlines().count("Verified using v3 scheme (APK Signature Scheme v3): true") == 1
                and signing.splitlines().count("Verified using v3.1 scheme (APK Signature Scheme v3.1): false") == 1
                and "Verified using v3 scheme (APK Signature Scheme v3): false" not in signing.splitlines()
                and "Verified using v3.1 scheme (APK Signature Scheme v3.1): true" not in signing.splitlines(),
                "CERT_MISMATCH")
        require(isinstance(v2_signing, str), "CERT_MISMATCH")
        v2_rows = [line for line in v2_signing.splitlines() if "certificate SHA-256 digest:" in line]
        require(len(v2_rows) == 1 and re.fullmatch(
            r"(?:V2 Signer(?: #1)?|Signer(?: #1)?):? certificate SHA-256 digest:[ \t]*[0-9a-fA-F]{64}[ \t]*",
            v2_rows[0]) is not None, "CERT_MISMATCH")
        require("Verified using v3 scheme (APK Signature Scheme v3): true" not in v2_signing.splitlines()
                and "Verified using v3.1 scheme (APK Signature Scheme v3.1): true" not in v2_signing.splitlines(),
                "CERT_MISMATCH")
        check_metadata(badging, v2_signing, version, cert)
        return
    parsed = [re.fullmatch(
        r"(?:(V(?:1|2|3(?:\.[12])?|4)) )?(Signer(?: #1)?):? certificate SHA-256 digest:[ \t]*([0-9a-fA-F]{64})[ \t]*",
        line) for line in rows]
    require(bool(parsed) and all(parsed), "CERT_MISMATCH")
    schemes = [m.group(1) for m in parsed]
    require(all(m.group(3).lower() == cert for m in parsed), "CERT_MISMATCH")
    if None in schemes:
        require(schemes == [None], "CERT_MISMATCH")
    else:
        require("V2" in schemes and len(schemes) == len(set(schemes)), "CERT_MISMATCH")


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "JSON_DUPLICATE")
        result[key] = value
    return result


def check_assets(apk, head, version):
    with zipfile.ZipFile(apk) as z:
        names = z.namelist()
        require(len(names) == len(set(names)), "ZIP_DUPLICATE")
        def read(name, limit):
            require(name in names and z.getinfo(name).file_size <= limit, "ASSET_MISSING_OR_SIZE")
            return z.read(name)
        config = json.loads(read(CONFIG, 65536), object_pairs_hook=unique)
        require(config.get("appId") == PACKAGE and config.get("appName") == "FR Finance"
                and config.get("server") == {"androidScheme": "https", "cleartext": False},
                "CAPACITOR_CONFIG")
        receipt = json.loads(read(MARKER, 65536), object_pairs_hook=unique)
        require(receipt == marker(head, version) and type(receipt["version_code"]) is int,
                "BUILD_MARKER")
        js = [n for n in names if n.startswith("assets/public/assets/") and n.endswith(".js")]
        require(bool(js) and sum(z.getinfo(n).file_size for n in js) <= MAX_ASSETS, "JS_SCOPE")
        origin = False
        build = False
        for name in js:
            data = read(name, MAX_ENTRY)
            require(b"http://127.0.0.1:8000" not in data, "LOCAL_API")
            origin |= ORIGIN.encode() in data
            build |= head[:7].encode() in data
        require(origin and build, "BUNDLED_ORIGIN_OR_BUILD")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for part in iter(lambda: f.read(1024 * 1024), b""):
            h.update(part)
    return h.hexdigest()


def verify(apk, head, version, cert, aapt, signer):
    inputs(head, version, cert)
    require(apk.is_file() and not apk.is_symlink(), "APK_FILE")
    before = digest(apk)
    def run(args):
        return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=120)
    badging = run([aapt, "dump", "badging", str(apk)])
    signing = run([signer, "verify", "--verbose", "--print-certs", str(apk)])
    v2_signing = None
    if any(line.startswith("V3.0 Signer: certificate SHA-256 digest:") for line in signing.splitlines()):
        v2_signing = run([signer, "verify", "--verbose", "--print-certs",
                          "--min-sdk-version", "24", "--max-sdk-version", "27", str(apk)])
    check_metadata(badging, signing, version, cert, v2_signing=v2_signing)
    check_assets(apk, head, version)
    require(digest(apk) == before, "APK_CHANGED")
    return {**marker(head, version), "application_id": PACKAGE,
            "certificate_sha256": cert, "apk_sha256": before,
            "signature_v2": True, "distribution": "NOT_AUTHORIZED",
            "runtime_and_device": "NOT_ATTESTED"}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("apk", type=Path)
    p.add_argument("--head", required=True)
    p.add_argument("--version", type=int, required=True)
    p.add_argument("--cert", required=True)
    p.add_argument("--aapt", required=True)
    p.add_argument("--apksigner", required=True)
    args = p.parse_args()
    try:
        print(json.dumps(verify(args.apk, args.head, args.version, args.cert,
                                args.aapt, args.apksigner), sort_keys=True))
    except (ValueError, OSError, KeyError, TypeError, AttributeError, zipfile.BadZipFile,
            subprocess.SubprocessError) as exc:
        reason = str(exc)
        raise SystemExit(reason if re.fullmatch("R51_[A-Z_0-9]+", reason) else "R51_VERIFICATION_FAILED") from None


if __name__ == "__main__":
    main()
