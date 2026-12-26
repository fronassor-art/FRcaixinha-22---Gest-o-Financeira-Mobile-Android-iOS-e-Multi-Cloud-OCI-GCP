"""Offline assembly of the exact reviewed R105B50 launcher.
This module does not approve a SHA, sign decisions, provision trust or launch.
The caller must independently verify CI and the approved source head.
"""
import ast
import hashlib
import re

MARKER = b'raise RuntimeError("PRIVATE_CONFIGURATION_REQUIRED")  # R105B51_PRIVATE_CONFIG\n'
TEMPLATE_PIN = 'dd5beaa599060dba7e1615b9d5f614f7f4decb75d0514511254db60bb7f92dbe'
PARENT_PIN = 'd67c7f557cfeae3e5be1da9f54f74532b44b39d9d8e395b041ff711dd6417810'
OLD_SOURCE = 'ca3a0ffe8a4bbd8d64d6c0818256de129fbc2d11'
CONFIG_NAMES = ('HEAD', 'PLAN', 'REPORT', 'OVERLAY', 'TREE', 'RECOVERY',
                'BASE_PACKAGE', 'GOVERNANCE_HEAD', 'PARENT_INSTALLER',
                'SOURCE_HEAD', 'PUBLIC_GATE_SHA256', 'PUBLIC_GATE_BLOB',
                'OWNER_PIN', 'EVIDENCE_PINS', 'EVIDENCE_SHA256',
                'PUBLIC_GATE_SOURCE', 'TRUST_PATH', 'NATIVE_TRUST_NAME',
                'PREVIOUS_REVIEW_SHA256', 'MAX', 'MODULES', 'ALIASES', 'BUNDLE')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def split_verified(template, parent, template_pin, parent_pin):
    """Inputs are bytes and independently obtained pins, not approval data."""
    require(type(template) is bytes and type(parent) is bytes, 'BYTES')
    require(0 < len(template) <= 65536 and 0 < len(parent) <= 2097152, 'SIZE')
    require(sha(template) == template_pin and sha(parent) == parent_pin, 'PIN')
    require(template.count(MARKER) == 1, 'TEMPLATE_MARKER')
    prefix, suffix = template.split(MARKER)
    require(prefix and suffix and parent.startswith(prefix) and parent.endswith(suffix), 'BODY_CHANGED')
    header = parent[len(prefix):len(parent)-len(suffix)]
    require(header and header.endswith(b'\n') and prefix + header + suffix == parent, 'ROUNDTRIP')
    return prefix, header, suffix


def assemble(template, parent, target_source):
    require(type(target_source) is str and re.fullmatch('[0-9a-f]{40}', target_source)
            and target_source != '0' * 40, 'TARGET_SHA')
    prefix, header, suffix = split_verified(template, parent, TEMPLATE_PIN, PARENT_PIN)
    # This is an inspection of already pinned source, not evaluation of data.
    nodes = ast.parse(header).body
    require(len(nodes) == len(CONFIG_NAMES) and all(
        isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
        for node in nodes), 'HEADER_ASSIGNMENTS')
    require(tuple(n.targets[0].id for n in nodes) == CONFIG_NAMES, 'HEADER_NAMES')
    old = ("SOURCE_HEAD='" + OLD_SOURCE + "'\n").encode('ascii')
    new = ("SOURCE_HEAD='" + target_source + "'\n").encode('ascii')
    require(header.count(old) == 1, 'SOURCE_PIN')
    candidate = prefix + header.replace(old, new, 1) + suffix
    require(candidate[:len(prefix)] == prefix and candidate[-len(suffix):] == suffix, 'BODY_CHANGED')
    require(len(candidate) == len(parent), 'SIZE_CHANGED')
    compile(candidate, '<private candidate>', 'exec')
    return candidate
