"""M42010: compare an offline systemd observation with the reviewed unit.

This is a shape/consistency check, not a trusted live attestation. No commands,
host access, environment contents, secrets, installation or authorization.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import re

from .oci_staging_bootstrap_plan import TEMPLATES, _REVIEWED_TEMPLATE_SHA256

UNIT = "fr-finance-staging-api.service"
_EXEC = "/opt/fr-finance/venv/bin/uvicorn"
_ARGV = _EXEC + " app.main:app --host 127.0.0.1 --port 8000 --workers 1"
_EXPECTED = {
    "Id": UNIT,
    "LoadState": "loaded",
    "FragmentPath": "/etc/systemd/system/" + UNIT,
    "DropInPaths": "",
    "NeedDaemonReload": "no",
    "Transient": "no",
    "Type": "simple",
    "User": "frfinance",
    "Group": "frfinance",
    "DynamicUser": "no",
    "SupplementaryGroups": "",
    "WorkingDirectory": "/opt/fr-finance/current/backend",
    "RootDirectory": "",
    "RootImage": "",
    "EnvironmentFiles": "/run/fr-finance/runtime.env (ignore_errors=no)",
    "ExecCondition": "",
    "ExecStartPre": "",
    "ExecStartPost": "",
    "ExecReload": "",
    "ExecStop": "",
    "ExecStopPost": "",
    "Restart": "on-failure",
    "NoNewPrivileges": "yes",
    "ProtectSystem": "strict",
    "ProtectHome": "yes",
    "PrivateTmp": "yes",
    "UMask": "0077",
    "CapabilityBoundingSet": "",
    "AmbientCapabilities": "",
    "RestrictSUIDSGID": "yes",
    "LockPersonality": "yes",
    "PAMName": "",
}
# Do not request Environment or any secret-bearing property. EnvironmentFiles
# is the path only; the file contents must never be supplied to this evaluator.
OBSERVATION_PROPERTIES = tuple(_EXPECTED) + ("RestrictAddressFamilies", "ExecStart")
_PENDING = (
    "TRUSTED_HOST_AND_OBSERVATION_PROVENANCE",
    "OS_ARM64_VERSION_PATCHES_AND_SSH",
    "UNIT_CONDITION_AND_RUNTIME_ENVIRONMENT",
    "PROCESS_PID_UID_GROUPS_SHA_AND_LISTENERS",
    "VAULT_IAM_DATABASE_TLS_RLS_RESTORE",
    "HTTPS_FIREWALL_AND_INDEPENDENT_ACCEPTANCE",
)


@dataclass(frozen=True)
class UnitEvidenceReview:
    fragment_sha256: str
    compared_properties: int
    pending_evidence: tuple[str, ...] = _PENDING
    snapshot_consistent: bool = True
    live_attested: bool = False
    deployment_authorized: bool = False
    production_authorized: bool = False


class UnitEvidenceBlocked(ValueError):
    """Fixed reason codes only: never echo untrusted input."""


def _parse_snapshot(snapshot: str) -> dict[str, str]:
    if (type(snapshot) is not str or not 0 < len(snapshot) <= 20_000
            or not snapshot.isascii()
            or any(ord(c) < 32 and c != "\n" for c in snapshot)
            or "\x7f" in snapshot):
        raise UnitEvidenceBlocked("UNIT_SNAPSHOT_INVALID")
    result = {}
    for line in snapshot.splitlines():
        key, sep, value = line.partition("=")
        if not sep or key not in OBSERVATION_PROPERTIES:
            raise UnitEvidenceBlocked("UNIT_PROPERTY_UNEXPECTED")
        if key in result:
            raise UnitEvidenceBlocked("UNIT_PROPERTY_DUPLICATE")
        result[key] = value
    if set(result) != set(OBSERVATION_PROPERTIES):
        raise UnitEvidenceBlocked("UNIT_PROPERTY_MISSING")
    return result


def review_unit_snapshot(snapshot: str, fragment: bytes) -> UnitEvidenceReview:
    """Compare exact fragment bytes and selected effective unit properties.

    The caller supplies an offline observation, not an authority. A fabricated
    observation can pass; no production gate consumes this result as evidence
    of authenticity. Unknown formats fail closed until reviewed on Ubuntu.
    """
    if type(fragment) is not bytes or not 0 < len(fragment) <= 20_000:
        raise UnitEvidenceBlocked("UNIT_FRAGMENT_INVALID")
    digest = sha256(fragment).hexdigest()
    if digest != _REVIEWED_TEMPLATE_SHA256[TEMPLATES[0]]:
        raise UnitEvidenceBlocked("UNIT_FRAGMENT_UNREVIEWED")
    values = _parse_snapshot(snapshot)
    for key, expected in _EXPECTED.items():
        if values[key] != expected:
            # The key is from a fixed allowlist, not from arbitrary input.
            raise UnitEvidenceBlocked("UNIT_PROPERTY_MISMATCH_" + key)
    families = values["RestrictAddressFamilies"].split(" ")
    if len(families) != 3 or set(families) != {"AF_INET", "AF_INET6", "AF_UNIX"}:
        raise UnitEvidenceBlocked("UNIT_ADDRESS_FAMILIES_MISMATCH")
    # systemctl show encodes one command as a structured string. Compare path,
    # argv and ignore_errors exactly; allow only non-semantic status metadata
    # after those fields. Do not accept extra command blocks or arbitrary keys.
    prefix = "{ path=" + _EXEC + " ; argv[]=" + _ARGV + " ; ignore_errors=no ; "
    metadata = values["ExecStart"]
    if not metadata.startswith(prefix) or not re.fullmatch(
        r"start_time=\[[^\[\]{};]*\] ; stop_time=\[[^\[\]{};]*\] ; "
        r"pid=[0-9]+ ; code=[A-Za-z0-9_()/-]+ ; status=[A-Za-z0-9_()/-]+ \}",
        metadata[len(prefix):],
    ):
        raise UnitEvidenceBlocked("UNIT_EXECSTART_MISMATCH")
    return UnitEvidenceReview(digest, len(values))
