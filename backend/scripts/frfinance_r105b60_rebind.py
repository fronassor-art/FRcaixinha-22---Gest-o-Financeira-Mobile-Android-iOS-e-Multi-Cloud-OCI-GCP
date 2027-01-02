"""Deterministic offline correction of the R105B52 private launcher.
No provisioning, signing, network, service or DB operation. Exact inputs only.
"""
import hashlib
import re

PARENT = '4176f704268586a224441c591cfa4d1e3f86fe7a03f2dd08ae405eab3c3ec521'
SOURCE = 'b3a99bca9c372750e3942d77666b50612690eb2b'
OLD_STATUS = '8450bc63b54b6c908959b4e2894a83a525c7de5940da6c92987322f05ab42288'
NEW_STATUS = 'dfed1b5ec95f4c693b7c16aa4d812de43d1dc0ddf27b47fe365b4f87ad04ecee'
OLD_LIB = '1cce3fa7a28704a717cddac864605dbcc9456aee5a8f10784baa84487aa6f02b'
NEW_LIB = 'f0297de24c7bd9e01d0edd75697eb780884ecec6fbe079d8b330696e08c2987f'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def once(raw, old, new):
    require(raw.count(old) == 1, 'PATCH_ANCHOR')
    return raw.replace(old, new, 1)


# Exact same transformation validated on the VM by R105B59. Injected verbatim
# into the new launcher; original library bytes remain unchanged in the bundle.
LIBRARY_FUNCTION = '''def reviewed_library(raw):
    need(type(raw) is bytes and sha(raw)==\'1cce3fa7a28704a717cddac864605dbcc9456aee5a8f10784baa84487aa6f02b\',\'ORIGINAL_LIBRARY_PIN\')
    old=b"STATUS=\'8450bc63b54b6c908959b4e2894a83a525c7de5940da6c92987322f05ab42288\'\\n"
    new=b"STATUS=\'dfed1b5ec95f4c693b7c16aa4d812de43d1dc0ddf27b47fe365b4f87ad04ecee\'\\n"
    need(raw.count(old)==1,\'DPKG_STATUS_ANCHOR\')
    result=raw.replace(old,new,1)
    need(sha(result)==\'f0297de24c7bd9e01d0edd75697eb780884ecec6fbe079d8b330696e08c2987f\',\'REVIEWED_LIBRARY_PIN\')
    return result

'''


def reviewed_library(raw):
    # Execute only our constant function, never the supplied library.
    scope = {'need': require, 'sha': sha}
    exec(compile(LIBRARY_FUNCTION, '<fixed correction>', 'exec'), scope)
    return scope['reviewed_library'](raw)


def transform(parent, target):
    """Pure transformation. Caller independently pins target and CI."""
    require(type(parent) is bytes and 0 < len(parent) <= 2097152, 'PARENT_SIZE')
    require(type(target) is str and re.fullmatch('[0-9a-f]{40}', target) and target not in (SOURCE, '0'*40), 'TARGET_SHA')
    require(sha(parent) == PARENT, 'PARENT_PIN')
    return _transform(parent, target)


def _transform(parent, target):
    raw = once(parent, ("SOURCE_HEAD='"+SOURCE+"'\n").encode(), ("SOURCE_HEAD='"+target+"'\n").encode())
    # Native trust constant, VM trust constant, bootstrap literal.
    require(raw.count(b'frfinance-r105b50-owner-trust.json') == 3, 'TRUST_PATH_COUNT')
    raw = raw.replace(b'frfinance-r105b50-owner-trust.json', b'frfinance-r105b60-owner-trust.json')
    for suffix in (b'EXECUTION_MANIFEST_V1', b'OWNER_TECHNICAL_ACCEPTANCE_V1', b'OWNER_SPECIFIC_OPENING_V1'):
        raw = once(raw, b'FR_FINANCE_R105B50_'+suffix, b'FR_FINANCE_R105B60_'+suffix)
    anchor = b'def run_vm(env,modules,gate):\n'
    raw = once(raw, anchor, LIBRARY_FUNCTION.encode('ascii') + anchor)
    raw = once(raw, b"compile(obj['source'],'r105b23_exact_vm','exec')", b"compile(reviewed_library(obj['source'].encode('utf-8')),'r105b23_exact_vm','exec')")
    raw = once(raw, b"'previous_review_sha256':PREVIOUS_REVIEW_SHA256,", ("'previous_review_sha256':PREVIOUS_REVIEW_SHA256,'r105b60_parent_sha256':'"+PARENT+"','reviewed_library_sha256':'"+NEW_LIB+"','dpkg_status_sha256':'"+NEW_STATUS+"',").encode())
    # R105B52 original admission still verifies the original source in wire;
    # exact corrected library is compiled only at the existing VM boundary.
    compile(raw, '<corrected private launcher>', 'exec')
    return raw
