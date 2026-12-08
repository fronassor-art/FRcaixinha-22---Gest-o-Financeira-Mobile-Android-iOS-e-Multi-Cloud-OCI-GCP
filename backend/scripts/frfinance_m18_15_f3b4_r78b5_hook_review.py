#!/usr/bin/env python3
"""P5: offline interpretation of the operator's P4 hook digest inventory.

This is a transcribed subset, not a complete P4 receipt or a live host proof.
No command execution, network, installation, or backup creation.
"""
import hashlib
import json

P4_HEAD = "da94f709605b1e53e1b1dbe447b9b221b58b5c9e"
P4_EXECUTOR = "f983e60c6141d4935b30f62edff62d67d43a1b5408e1a0f89020a573dc144302"
P4_HOOKS = {
    "APT::Update::Post-Invoke-Success": ["ba754977bfc8d8ac103b59bad93036f4b4df980310bb9e5c7ddd53a4fe1029d0"],
    "APT::Update::Post-Invoke-Success::": [
        "327b34461262048bbd85f65ac6c8169f99cfc1e4ff3fc85e0d0867765ccd3f63",
        "89f843eb1d6e413c8d1decb30f0bdab20fafddb838003978bac0e6f43136c87b",
        "b15c1b347974efaab0a65a145778a10c31ae25e790c10790d8ec023767350029",
        "ec9e2fc1df5d1f536b327883191db015ec7d7a7ec7708d8a00b73c9925340b46",
        "f21afbd01ae17f70d75472b69c1054dbac4abaca87f911ea0e4c16e7ff53a44c"],
    "APT::Update::Pre-Invoke": ["fef1fac1fbf5323bf5732781bb45acf7a34c2c954341050f768b2af05f29ed6a"],
    "APT::Update::Pre-Invoke::": ["7bd5cff978d24b6b4d1981c72e105d93f3ff29b3ed6996921d09df9fbbf9bf5a5"],
    "DPkg::Post-Invoke": ["273bfdb776341f219a619a21110d8ed550fac2d2e39428e0355de9df47f49621"],
    "DPkg::Post-Invoke::": [
        "778fc8476ef1432852b401b7f3a77da83cc4c14080e014676092f026e6947843",
        "874a70da45dd19d9fb932cf1be37f85e776b6de30d81260d7b2cd3d669b1bf2d",
        "92992c972a7634f5894f493afcfbc15a46dca911de1062d3ea5a1779ca59baca"],
    "DPkg::Pre-Install-Pkgs": ["65f110eec4a53e5925ce9690da650b98a95e094b8b42c4a2ab7bee48d66c54b4"],
    "DPkg::Pre-Install-Pkgs::": ["c26026540343e92294dd012ae819f6d7016f347ecbe1bf7e66abc77cbc96f14c"],
}
# Exact matches to public configuration candidates, never substring matches.
# The labels describe the command, not the safety or integrity of its executable.
CANDIDATES = (
    ("APT::Update::Post-Invoke-Success::", "if /usr/bin/test -w /var/cache/swcatalog -a -e /usr/bin/appstreamcli; then appstreamcli refresh --source=os > /dev/null || true; fi", "APPSTREAM_CACHE"),
    ("APT::Update::Post-Invoke-Success::", "/usr/lib/update-notifier/update-motd-updates-available 2>/dev/null || true", "UPDATE_NOTIFIER"),
    ("APT::Update::Post-Invoke-Success::", "touch /var/lib/apt/periodic/update-success-stamp 2>/dev/null || true", "UPDATE_STAMP"),
    ("APT::Update::Post-Invoke-Success::", "if /usr/bin/test -w /var/lib/command-not-found/ -a -e /usr/lib/cnf-update-db; then /usr/lib/cnf-update-db > /dev/null; fi", "COMMAND_NOT_FOUND_CACHE"),
    ("APT::Update::Pre-Invoke::", "[ ! -e /run/systemd/system ] || [ $(id -u) -ne 0 ] || systemctl start --no-block apt-news.service esm-cache.service >/dev/null 2>&1 || true", "DIRECT_SYSTEMD_START"),
    ("DPkg::Post-Invoke::", "if [ -d /var/lib/update-notifier ]; then touch /var/lib/update-notifier/dpkg-run-stamp; fi; /usr/lib/update-notifier/update-motd-updates-available 2>/dev/null || true", "UPDATE_NOTIFIER"),
    ("DPkg::Post-Invoke::", "test -x /usr/lib/needrestart/apt-pinvoke && /usr/lib/needrestart/apt-pinvoke -m u || true", "NEEDRESTART_UBUNTU_MODE"),
    ("DPkg::Pre-Install-Pkgs::", "/usr/sbin/dpkg-preconfigure --apt || true", "DEBCONF_PRECONFIGURE"),
)
P4_STATUS = "1a3e8c586206f494bdeaf5e241fea3592212c586bf60f3fcde0a9bcc262ef71a"
P4_METADATA = "cfb8cffb9f50c83b05bc84222cadf480c6ec1f8b1e38c4572a498a975191c92a"
P4_WITNESS = "23e01830ca8f61d5db3ab0b132cce4cb64c599d7358d549dfae4b3f90621ff77"
P4_HANDLER = "591a58ad4e6d2df6746382af57b4b14b96aa4b7558d679f4fef75ebdf18eed53"
P4_CONFIG = {
    "/etc/dpkg/dpkg.cfg": {"hook_lines": 0, "sha256": "fead43b89af3ea5691c48f32d7fe1ba0f7ab229fb5d230f612d76fe8e6f5a015"},
    "/etc/dpkg/dpkg.cfg.d/needrestart": {"hook_lines": 0, "sha256": "a906969392a7a72cbe731718792a98c396f8aee414760b8b0c51fbc7477d5ca7"},
}
PRESERVATION = {
    "authority": "TERMUX_UNCHANGED", "production": "BLOCKED",
    "deployment": "NOT_AUTHORIZED", "package_downloads": "NONE",
    "package_installations": "NONE", "service_starts": "NONE",
    "service_reloads": "NONE", "database_connections": "NONE",
    "persistent_db_writes": "NONE", "public_listener": "NONE",
    "rollback_proof": "PENDING_NOT_CREATED_OR_RESTORED",
}
MAINTENANCE = ["apt-daily.timer", "apt-daily-upgrade.timer", "unattended-upgrades.service"]

class Blocked(ValueError):
    pass

def require(condition, reason):
    if not condition:
        raise Blocked(reason)

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def line_hash(key, command):
    return sha((key + ' "' + command + '";').encode("utf-8"))

def classify(inventory):
    require(inventory == P4_HOOKS, "P4_HOOK_DRIFT")
    known = {(key, line_hash(key, command)): label for key, command, label in CANDIDATES}
    for key in P4_HOOKS:
        if not key.endswith("::"):
            known[key, line_hash(key, "")] = "EMPTY_CONTAINER"
    rows = []
    for key, digests in sorted(inventory.items()):
        for digest in digests:
            rows.append({"key": key, "sha256": digest,
                         "classification": known.get((key, digest), "UNRESOLVED")})
    return rows

def review(report):
    """Validate selected historical fields only; never imply full receipt validation."""
    require(type(report) is dict, "P4_REPORT_TYPE")
    require(report.get("source_head") == P4_HEAD and report.get("executor_sha256") == P4_EXECUTOR
            and report.get("result") == "EXACT_P3_TRIGGER_DIVERSION_HOOK_REVIEW_NO_INSTALL"
            and report.get("host_witness_sha256") == P4_WITNESS, "P4_LINEAGE")
    require(all(report.get(k) == v for k, v in PRESERVATION.items()), "P4_PRESERVATION")
    p4 = report.get("p4")
    pre = report.get("b2_preinstall")
    conflicts = report.get("conflicts")
    require(all(type(x) is dict for x in (p4, pre, conflicts)), "P4_FIELDS")
    require(p4.get("p3_metadata_sha256") == P4_METADATA
            and pre.get("dpkg_status_sha256") == P4_STATUS, "P4_METADATA_DRIFT")
    require(type(p4.get("pending_status_trigger_fields")) is int
            and p4["pending_status_trigger_fields"] == 0, "P4_PENDING_TRIGGERS")
    require(p4.get("dpkg_config") == P4_CONFIG, "P4_DPKG_CONFIG_DRIFT")
    handler = p4.get("man_db_postinst")
    require(type(handler) is str and len(handler) <= 32768
            and sha(handler.encode("utf-8")) == P4_HANDLER, "P4_HANDLER_DRIFT")
    require(conflicts.get("package_maintenance_observed_active") == MAINTENANCE,
            "P4_MAINTENANCE_DRIFT")
    require(conflicts.get("application_units_not_inactive") == []
            and conflicts.get("existing_caddy_account") is False
            and conflicts.get("preexisting_paths") == [], "P4_CONFLICT")
    rows = classify(p4.get("apt_hook_hashes"))
    return {
        "scope": "HISTORICAL_SUBSET_REVIEW_NOT_FULL_RECEIPT_OR_LIVE_PROOF",
        "source_head": P4_HEAD,
        "hooks": rows,
        "unresolved": sum(row["classification"] == "UNRESOLVED" for row in rows),
        "required_next": [
            "REVIEW_TWO_UNRESOLVED_HOOKS_WITHOUT_SECRET_EXPORT",
            "VERIFY_EXACT_HOOK_EXECUTABLES_AND_NEEDRESTART_EFFECTIVE_CONFIGURATION",
            "REVIEW_APT_HOOKS_OUTSIDE_P4_FILTER_AND_TRANSACTION_ENVIRONMENT",
            "APPROVE_ENCRYPTED_FULL_OS_RECOVERY_SCOPE_AND_COST",
            "PROVE_RESTORE_WITHOUT_AUTHORITY_TRANSFER",
            "PROVE_EXCLUSIVE_APT_DPKG_TRANSACTION_AND_NO_EXTERNAL_STARTS",
            "SEPARATE_EXPLICIT_INSTALL_ACCOUNT_CREATION_AND_RELOAD_CONSENT",
        ],
        "installation": "NOT_AUTHORIZED", "production": "BLOCKED",
        "authority": "TERMUX_UNCHANGED", "backup": "NOT_CREATED_OR_RESTORED",
    }

if __name__ == "__main__":
    # Print only the historical digest interpretation, not a receipt; no stdin or host access.
    print(json.dumps({"scope": "TRANSCRIBED_P4_HOOK_INVENTORY_ONLY", "hooks": classify(P4_HOOKS),
                      "installation": "NOT_AUTHORIZED", "production": "BLOCKED"}, sort_keys=True))
