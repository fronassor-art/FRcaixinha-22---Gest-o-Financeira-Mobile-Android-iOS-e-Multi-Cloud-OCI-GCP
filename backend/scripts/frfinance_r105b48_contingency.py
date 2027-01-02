"""Offline, public-safe contingency evidence gate. No I/O or authorization."""
import hashlib
import json
import re


class EvidenceError(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise EvidenceError(code)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=True, allow_nan=False).encode('ascii') + b'\n'


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'DUPLICATE_KEY')
        result[key] = value
    return result


def parse(raw):
    require(type(raw) is bytes and 0 < len(raw) <= 65536, 'SIZE')
    try:
        value = json.loads(raw, object_pairs_hook=unique)
        require(type(value) is dict and canonical(value) == raw, 'CANONICAL')
        return value
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise EvidenceError('INVALID_RECORD') from exc


PIN_FIELDS = ('governance_head', 'historical_installer_sha256', 'plan_sha256',
              'prior_trust_sha256', 'prior_contingency_sha256',
              'recovery_plan_sha256', 'operator_transcript_sha256',
              'rules_sha256', 'etag_sha256')
STATUS = {
    'schema': 'FR_FINANCE_R105B48_CONTINGENCY_EVIDENCE_V1',
    'evidence_origin': 'OPERATOR_SUPPLIED_TERMUX_OUTPUT',
    'effective_oci_write': 'CONDITIONAL_SAME_RULES_ACCEPTED_HTTP_200',
    'alternate_console': 'PREVIOUSLY_CONFIRMED_BY_OWNER_NOT_RETESTED',
    'actual_emergency_recovery': 'NOT_TESTED',
    'residual_risk': 'OCI_RULE_REMOVAL_NOT_GUARANTEED_WITHIN_600S_ON_TOTAL_FAILURE',
    'owner_risk_acceptance': 'CONDITIONAL_CHAT_APPROVAL_NOT_CRYPTOGRAPHIC_SIGNATURE',
    'opening_authorization': 'NOT_ISSUED',
    'trust_rebind': 'NOT_EXECUTED',
    'production': 'BLOCKED',
}


def validate(raw, pins):
    """Compare exact independently supplied pins; never infer recovery or GO."""
    require(type(pins) is dict and set(pins) == set(PIN_FIELDS), 'PIN_SCHEMA')
    for key, value in pins.items():
        size = 40 if key == 'governance_head' else 64
        require(type(value) is str and re.fullmatch('[0-9a-f]{%d}' % size, value), 'PIN_FORMAT')
    expected = dict(STATUS, **pins)
    require(parse(raw) == expected, 'EVIDENCE_MISMATCH')
    return hashlib.sha256(raw).hexdigest()


def bind(raw, pins, installer_sha256, manifest_sha256, owner_key, owner_pin):
    """Construct new trust bytes only; caller owns durable custody and deployment."""
    validate(raw, pins)
    for value in (installer_sha256, manifest_sha256, owner_pin):
        require(type(value) is str and re.fullmatch('[0-9a-f]{64}', value), 'BIND_PIN')
    require(type(owner_key) is bytes and len(owner_key) == 32, 'OWNER_KEY')
    require(hashlib.sha256(owner_key).hexdigest() == owner_pin, 'OWNER_PIN')
    import base64
    return canonical({
        'schema': 'FR_FINANCE_R105B48_OWNER_TRUST_V1',
        'installer_sha256': installer_sha256,
        'execution_manifest_sha256': manifest_sha256,
        'recovery_plan_sha256': pins['recovery_plan_sha256'],
        'governance_head': pins['governance_head'],
        'owner_key': base64.b64encode(owner_key).decode('ascii'),
        'owner_pin': owner_pin,
    })
