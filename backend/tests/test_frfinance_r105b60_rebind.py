import hashlib
import pathlib
import runpy
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent
PATH = ROOT.parent / 'scripts' / 'frfinance_r105b60_rebind.py'
if not PATH.is_file():
    PATH = ROOT / 'frfinance_r105b60_rebind.py'
m = runpy.run_path(str(PATH))
TARGET = 'a'*40
FIXTURE = ("SOURCE_HEAD='"+m['SOURCE']+"'\n"
    "TRUST_PATH='/root/frfinance-r105b50-owner-trust.json'\n"
    "NATIVE_TRUST_NAME='.frfinance-r105b50-owner-trust.json'\n"
    "BOOTSTRAP=\"/root/frfinance-r105b50-owner-trust.json\"\n"
    "def manifest():\n    return {'schema':'FR_FINANCE_R105B50_EXECUTION_MANIFEST_V1','previous_review_sha256':PREVIOUS_REVIEW_SHA256,}\n"
    "R='FR_FINANCE_R105B50_OWNER_TECHNICAL_ACCEPTANCE_V1'\n"
    "A='FR_FINANCE_R105B50_OWNER_SPECIFIC_OPENING_V1'\n"
    "def run_vm(env,modules,gate):\n    obj=env['payload'];compile(obj['source'],'r105b23_exact_vm','exec')\n").encode()


class CorrectionTests(unittest.TestCase):
    def test_wrong_parent(self):
        with self.assertRaisesRegex(ValueError, 'PARENT_PIN'):
            m['transform'](FIXTURE, TARGET)

    def test_wrong_target(self):
        for target in ('bad', '0'*40, m['SOURCE'], None):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, 'TARGET_SHA'):
                m['transform'](FIXTURE, target)

    def test_transform_exact(self):
        out = m['_transform'](FIXTURE, TARGET)
        compile(out, 'test', 'exec')
        self.assertIn(TARGET.encode(), out)
        self.assertNotIn(m['SOURCE'].encode(), out)
        self.assertEqual(out.count(b'frfinance-r105b60-owner-trust.json'), 3)
        self.assertNotIn(b'frfinance-r105b50-owner-trust.json', out)
        self.assertIn(b'FR_FINANCE_R105B60_OWNER_TECHNICAL_ACCEPTANCE_V1', out)
        self.assertIn(b'FR_FINANCE_R105B60_OWNER_SPECIFIC_OPENING_V1', out)
        self.assertIn(b'FR_FINANCE_R105B60_EXECUTION_MANIFEST_V1', out)
        self.assertIn(m['NEW_LIB'].encode(), out)
        self.assertIn(m['PARENT'].encode(), out)
        self.assertIn(b"compile(reviewed_library(obj['source'].encode('utf-8'))", out)

    def test_deterministic(self):
        self.assertEqual(m['_transform'](FIXTURE, TARGET), m['_transform'](FIXTURE, TARGET))

    def test_anchor_missing(self):
        with self.assertRaisesRegex(ValueError, 'PATCH_ANCHOR'):
            m['_transform'](FIXTURE.replace(b'def run_vm(', b'def run_other('), TARGET)

    def test_anchor_duplicate(self):
        with self.assertRaisesRegex(ValueError, 'PATCH_ANCHOR'):
            m['_transform'](FIXTURE+FIXTURE, TARGET)

    def test_trust_path_count(self):
        with self.assertRaisesRegex(ValueError, 'TRUST_PATH_COUNT'):
            m['_transform'](FIXTURE.replace(b'frfinance-r105b50-owner-trust.json', b'other', 1), TARGET)

    def test_reject_wrong_library(self):
        with self.assertRaisesRegex(ValueError, 'ORIGINAL_LIBRARY_PIN'):
            m['reviewed_library'](b'anything')

    def test_reject_library_wrong_type(self):
        with self.assertRaisesRegex(ValueError, 'ORIGINAL_LIBRARY_PIN'):
            m['reviewed_library']('anything')

    def test_literal_only_synthetic(self):
        old = ("STATUS='"+m['OLD_STATUS']+"'\nOTHER=1\n").encode()
        new = old.replace(m['OLD_STATUS'].encode(), m['NEW_STATUS'].encode())
        def check(ok, reason):
            if not ok:
                raise ValueError(reason)
        scope = {'need': check, 'sha': lambda raw: m['OLD_LIB'] if raw == old else m['NEW_LIB'] if raw == new else 'bad'}
        exec(m['LIBRARY_FUNCTION'], scope)
        self.assertEqual(scope['reviewed_library'](old), new)
        scope['sha'] = lambda raw: m['OLD_LIB'] if raw == old else 'bad'
        with self.assertRaisesRegex(ValueError, 'REVIEWED_LIBRARY_PIN'):
            scope['reviewed_library'](old)

    def test_input_anchor_without_match(self):
        scope = {'need': m['require'], 'sha': lambda raw: m['OLD_LIB']}
        exec(m['LIBRARY_FUNCTION'], scope)
        with self.assertRaisesRegex(ValueError, 'DPKG_STATUS_ANCHOR'):
            scope['reviewed_library'](b'no anchor')

    def test_input_anchor_duplicate(self):
        scope = {'need': m['require'], 'sha': lambda raw: m['OLD_LIB']}
        exec(m['LIBRARY_FUNCTION'], scope)
        raw = ("STATUS='"+m['OLD_STATUS']+"'\n").encode()*2
        with self.assertRaisesRegex(ValueError, 'DPKG_STATUS_ANCHOR'):
            scope['reviewed_library'](raw)


if __name__ == '__main__':
    unittest.main(verbosity=2)
