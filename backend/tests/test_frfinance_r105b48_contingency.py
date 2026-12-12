import hashlib
import importlib.util
import pathlib
import unittest

path = pathlib.Path(__file__).resolve().parent / 'frfinance_r105b48_contingency.py'
if not path.exists():
    path = pathlib.Path(__file__).resolve().parents[1] / 'scripts' / path.name
spec = importlib.util.spec_from_file_location('gate', path)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class Contingency(unittest.TestCase):
    def setUp(self):
        self.pins = {k: format(i + 1, '040x' if k == 'governance_head' else '064x')
                     for i, k in enumerate(gate.PIN_FIELDS)}
        self.record = dict(gate.STATUS, **self.pins)
        self.raw = gate.canonical(self.record)

    def reject(self, **changes):
        with self.assertRaises(gate.EvidenceError):
            gate.validate(gate.canonical(dict(self.record, **changes)), self.pins)

    def test_valid(self):
        self.assertEqual(len(gate.validate(self.raw, self.pins)), 64)

    def test_duplicate(self):
        with self.assertRaises(gate.EvidenceError):
            gate.validate(b'{"schema":1,"schema":2}\n', self.pins)

    def test_noncanonical(self):
        with self.assertRaises(gate.EvidenceError):
            gate.validate(self.raw + b' ', self.pins)

    def test_all_pins(self):
        for k in self.pins:
            with self.subTest(k=k):
                self.reject(**{k: '0' * len(self.pins[k])})

    def test_incomplete_pins(self):
        del self.pins['etag_sha256']
        with self.assertRaises(gate.EvidenceError):
            gate.validate(self.raw, self.pins)

    def test_fabricated_recovery(self):
        self.reject(actual_emergency_recovery='PASS')

    def test_opening(self):
        self.reject(opening_authorization='ISSUED')

    def test_production(self):
        self.reject(production='GO')

    def test_signature_claim(self):
        self.reject(owner_risk_acceptance='SIGNED')

    def test_alternate_claim(self):
        self.reject(alternate_console='RETESTED')

    def test_extra(self):
        self.reject(extra='value')

    def test_binding(self):
        raw = gate.bind(self.raw, self.pins, 'a' * 64, 'b' * 64, b'x' * 32, hashlib.sha256(b'x' * 32).hexdigest())
        trust = gate.parse(raw)
        self.assertEqual(trust['installer_sha256'], 'a' * 64)
        self.assertEqual(trust['execution_manifest_sha256'], 'b' * 64)
        self.assertNotIn('opening_authorization', trust)
        self.assertEqual(trust['schema'], 'FR_FINANCE_R105B48_OWNER_TRUST_V1')

    def test_binding_rejects_bad_key(self):
        with self.assertRaises(gate.EvidenceError):
            gate.bind(self.raw, self.pins, 'a' * 64, 'b' * 64, b'x', 'c' * 64)

    def test_binding_rejects_wrong_owner_pin(self):
        with self.assertRaises(gate.EvidenceError):
            gate.bind(self.raw, self.pins, 'a' * 64, 'b' * 64, b'x' * 32, 'c' * 64)

    def test_binding_rejects_wrong_manifest_format(self):
        with self.assertRaises(gate.EvidenceError):
            gate.bind(self.raw, self.pins, 'a' * 64, 'bad', b'x' * 32, hashlib.sha256(b'x' * 32).hexdigest())


if __name__ == '__main__':
    unittest.main()
