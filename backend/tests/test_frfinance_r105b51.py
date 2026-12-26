import hashlib
import importlib.util
import io
import pathlib
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch, Mock

HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS = HERE if (HERE / 'frfinance_r105b51_installer_template.py').exists() else HERE.parent / 'scripts'
spec = importlib.util.spec_from_file_location('assembler', SCRIPTS / 'frfinance_r105b51_assemble.py')
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
template = (SCRIPTS / 'frfinance_r105b51_installer_template.py').read_bytes()
fixture = template.replace(a.MARKER, b'MAX=2097152\nBUNDLE={}\n')
b = types.ModuleType('synthetic_template')
exec(compile(fixture, 'synthetic_template', 'exec'), b.__dict__)


class TemplateTests(unittest.TestCase):
    def test_exact_template(self):
        self.assertEqual(a.sha(template), a.TEMPLATE_PIN)
        self.assertEqual(template.count(a.MARKER), 1)
        compile(template, 'template', 'exec')

    def test_inert_without_configuration(self):
        result = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS / 'frfinance_r105b51_installer_template.py'), '--apply'], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'PRIVATE_CONFIGURATION_REQUIRED', result.stderr)

    def test_split_roundtrip(self):
        prefix, header, suffix = a.split_verified(template, fixture, a.sha(template), a.sha(fixture))
        self.assertEqual(prefix + header + suffix, fixture)
        self.assertEqual(prefix + a.MARKER + suffix, template)

    def test_split_changed_body(self):
        changed = fixture + b'# tamper\n'
        with self.assertRaisesRegex(ValueError, 'BODY_CHANGED'):
            a.split_verified(template, changed, a.sha(template), a.sha(changed))

    def test_split_wrong_pin(self):
        with self.assertRaisesRegex(ValueError, 'PIN'):
            a.split_verified(template, fixture, a.sha(template), '0'*64)

    def test_assemble_rejects_unpinned_parent(self):
        with self.assertRaisesRegex(ValueError, 'PIN'):
            a.assemble(template, fixture, 'a'*40)

    def test_assemble_rejects_malformed_target(self):
        with self.assertRaisesRegex(ValueError, 'TARGET_SHA'):
            a.assemble(template, fixture, 'not-a-sha')

    def synthetic_parent(self, extra=b''):
        header = b''.join((name + "='" + (a.OLD_SOURCE if name == 'SOURCE_HEAD' else 'synthetic') + "'\n").encode('ascii') for name in a.CONFIG_NAMES)
        return template.replace(a.MARKER, header + extra)

    def test_assemble_only_source_pin_changes(self):
        parent = self.synthetic_parent()
        with patch.object(a, 'PARENT_PIN', a.sha(parent)):
            self.assertEqual(a.assemble(template, parent, a.OLD_SOURCE), parent)
            target = 'a'*40
            expected = parent.replace(("SOURCE_HEAD='" + a.OLD_SOURCE + "'\n").encode(), ("SOURCE_HEAD='" + target + "'\n").encode(), 1)
            self.assertEqual(a.assemble(template, parent, target), expected)

    def test_assemble_rejects_extra_assignment(self):
        parent = self.synthetic_parent(b'EXTRA=1\n')
        with patch.object(a, 'PARENT_PIN', a.sha(parent)), self.assertRaisesRegex(ValueError, 'HEADER_ASSIGNMENTS'):
            a.assemble(template, parent, 'a'*40)

    def test_assemble_rejects_header_code(self):
        parent = self.synthetic_parent().replace(b"OWNER_PIN='synthetic'\n", b"print('not configuration')\n")
        with patch.object(a, 'PARENT_PIN', a.sha(parent)), self.assertRaisesRegex(ValueError, 'HEADER_ASSIGNMENTS'):
            a.assemble(template, parent, 'a'*40)

    def test_duplicate_json(self):
        with self.assertRaisesRegex(b.Stop, 'DUPLICATE_KEY'):
            b.parse(b'{"a":1,"a":2}')

    def test_private_file_custody(self):
        with tempfile.TemporaryDirectory() as directory:
            p = pathlib.Path(directory) / 'trust'
            p.write_bytes(b'private'); p.chmod(0o600)
            self.assertEqual(b.read_private(p), b'private')
            p.chmod(0o644)
            with self.assertRaisesRegex(b.Stop, 'PRIVATE_FILE_CUSTODY'):
                b.read_private(p)
            p.chmod(0o600); link = p.with_name('alias'); link.symlink_to(p)
            with self.assertRaisesRegex(b.Stop, 'PRIVATE_FILE_PATH'):
                b.read_private(link)

    def test_no_root_dispatch(self):
        with patch.object(b.os, 'geteuid', return_value=1000), patch.object(b, 'read_private') as read, patch.object(b, 'run_relay') as relay:
            with self.assertRaisesRegex(b.Stop, 'ROOT_ADMISSION'):
                b.dispatch('relay', b'', {}, b'')
            read.assert_not_called(); relay.assert_not_called()

    def test_forward_block_cleanup_allowed(self):
        transport = Mock(); gate = Mock(); gate.verify.side_effect = b.Stop('EXPIRED')
        c = b.AdmissionChannel(transport, gate, 'scope', 'client')
        with self.assertRaisesRegex(b.Stop, 'EXPIRED'):
            c.send({'op':'START'})
        transport.send.assert_not_called()
        c.send({'op':'STOP'}); transport.send.assert_called_once()

    def test_oci_addition_requires_gate(self):
        t = Mock(); t.get.return_value = types.SimpleNamespace(etag='E', rules={'ingress':['baseline']})
        net = types.SimpleNamespace(candidate_rule=lambda:'candidate', label_count=lambda x:x.count('candidate'))
        gate = Mock(); gate.verify.side_effect=b.Stop('EXPIRED')
        c = b.AdmissionTransport(t, gate, 'scope', net)
        with self.assertRaisesRegex(b.Stop, 'EXPIRED'):
            c.replace_ingress(['baseline','candidate'],if_match='E')
        t.replace_ingress.assert_not_called()

    def test_oci_cleanup_not_blocked_on_expiry(self):
        t = Mock(); t.get.return_value = types.SimpleNamespace(etag='E', rules={'ingress':['baseline','candidate']})
        net = types.SimpleNamespace(candidate_rule=lambda:'candidate', label_count=lambda x:x.count('candidate'))
        gate = Mock(); gate.verify.side_effect=b.Stop('EXPIRED')
        c = b.AdmissionTransport(t, gate, 'scope', net)
        c.replace_ingress(['baseline'],if_match='E')
        gate.verify.assert_not_called();t.replace_ingress.assert_called_once_with(['baseline'],if_match='E')
        with self.assertRaisesRegex(b.Stop, 'ADMISSION_DELTA_SCOPE'):
            c.replace_ingress([],if_match='E')

    def test_oci_etag_drift(self):
        t = Mock(); t.get.return_value = types.SimpleNamespace(etag='new', rules={'ingress':[]})
        gate=Mock(); c=b.AdmissionTransport(t,gate,'scope',Mock())
        with self.assertRaisesRegex(b.Stop,'ADMISSION_ETAG_DRIFT'):
            c.replace_ingress([],if_match='old')
        t.replace_ingress.assert_not_called();gate.verify.assert_not_called()

    def test_bootstrap_syntax(self):
        compile(b.BOOTSTRAP, 'bootstrap', 'exec')

    def test_wire_limit(self):
        with patch.object(b,'MAX',2):
            with self.assertRaisesRegex(b.Stop,'WIRE_PAYLOAD_LIMIT'):
                b.wire_payload(b'a',{})

if __name__ == '__main__':
    unittest.main(verbosity=2)
