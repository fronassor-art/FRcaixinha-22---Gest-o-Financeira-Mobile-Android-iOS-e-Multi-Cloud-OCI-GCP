"""Offline assembly only. Reviewed private inputs and exact pins are required.
No deployment, filesystem writes, trust provisioning, signing or network I/O.
"""
import ast
import base64
import hashlib
import json
import re
import zlib

NAMES = {
    'FR_Finance_R105B8_Transacao_OCI': ('plan', 'report'),
    'FR_Finance_R105B11_Vinculacao_Operacional': ('plan', 'report'),
    'FR_Finance_R105B16_Janela_Aprovada': ('prior_overlay',),
    'FR_Finance_R105B17_OCI_Binding': ('plan', 'report', 'overlay'),
    'FR_Finance_R105B18_Orquestracao': ('overlay',),
}
WRITE_NEW = b"def write_new(p, data, mode):\n    trusted(p)\n    req(not exists(p), 'FILE_COLLISION')\n    create(p, data, mode)\n    sync(p.parent)\n"
MAX = 2097152


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii') + b'\n'


def hexpin(value, size=64):
    return type(value) is str and re.fullmatch('[0-9a-f]{%d}' % size, value) is not None and value != '0' * size


def pinned(raw, pin):
    need(type(raw) is bytes and 0 < len(raw) <= MAX and hexpin(pin) and sha(raw) == pin, 'INPUT_PIN')
    return raw


def once(raw, old, new):
    need(raw.count(old) == 1, 'EXACT_ANCHOR')
    return raw.replace(old, new, 1)


def assignment(raw, name):
    nodes = [n for n in ast.parse(raw).body if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and n.targets[0].id == name]
    need(len(nodes) == 1, 'ASSIGNMENT')
    return nodes[0], ast.literal_eval(nodes[0].value)


def replace_node(raw, node, replacement):
    lines = raw.splitlines(keepends=True)
    need(node.col_offset == 0 and node.end_lineno >= node.lineno, 'NODE_SPAN')
    return b''.join(lines[:node.lineno-1]) + replacement.rstrip(b'\n') + b'\n' + b''.join(lines[node.end_lineno:])


def asset(bundle, key):
    item = bundle[key]
    need(type(item) is tuple and len(item) == 2 and type(item[0]) is str, 'ASSET_SCHEMA')
    compressed = base64.b64decode(item[0], validate=True)
    d = zlib.decompressobj()
    raw = d.decompress(compressed, MAX+1)
    need(d.eof and not d.unused_data and not d.unconsumed_tail, 'ASSET_STREAM')
    return pinned(raw, item[1])


def fix_library(old, b3, old_pin, b3_pin, new_pin):
    pinned(old, old_pin); pinned(b3, b3_pin)
    _, original = assignment(b3, 'REMOTE_ADDITION')
    need(type(original) is str, 'B3_SOURCE')
    found = [n for n in ast.parse(original).body if isinstance(n, ast.FunctionDef) and n.name == 'write_new']
    need(len(found) == 1 and ast.dump(found[0]) == ast.dump(ast.parse(WRITE_NEW).body[0]), 'ORIGINAL_FUNCTION')
    need(not any(isinstance(n, ast.FunctionDef) and n.name == 'write_new' for n in ast.parse(old).body), 'FUNCTION_ALREADY_PRESENT')
    fixed = old + b'\n' + WRITE_NEW
    pinned(fixed, new_pin); compile(fixed, '<reviewed library>', 'exec')
    return fixed


def rebind_modules(modules, old, new, manifest_pin):
    keys = {'plan', 'report', 'overlay', 'prior_overlay'}
    need(type(old) is dict and type(new) is dict and set(old) == set(new) == keys, 'BINDING_KEYS')
    need(all(hexpin(x) for x in [*old.values(), *new.values()]) and len(set([*old.values(), *new.values()])) == 8, 'BINDING_PINS')
    need(type(modules) is dict and set(NAMES) <= set(modules), 'MODULE_SET')
    result = {}
    for name, raw in modules.items():
        need(type(raw) is bytes and 0 < len(raw) <= MAX, 'MODULE_BYTES')
        actual = {k for k in keys if old[k].encode('ascii') in raw}
        need(actual == set(NAMES.get(name, ())), 'UNEXPECTED_MODULE_BINDINGS')
        for k in sorted(actual):
            raw = once(raw, old[k].encode('ascii'), new[k].encode('ascii'))
        compile(raw, name, 'exec'); result[name] = raw
    need(sha(canon({k: sha(v) for k,v in result.items()})) == manifest_pin, 'MODULE_MANIFEST_PIN')
    return result


def validate_proposal(old_report, report, old, new, source, library_pin, receipt_pin, authorization_pin, journal_pin):
    pinned(old_report, old['report']); pinned(report, new['report'])
    a = json.loads(old_report); b = json.loads(report)
    need(canon(a) == old_report and canon(b) == report, 'REPORT_CANONICAL')
    p = a['plan']; q = b['plan']
    need(type(p) is dict and type(q) is dict and set(p) == set(q) and sha(canon(p)) == old['plan'] and sha(canon(q)) == new['plan'], 'PLAN_PIN')
    need({k for k in p if p[k] != q[k]} == {'runtime_journal_sha256'} and hexpin(journal_pin) and q['runtime_journal_sha256'] == journal_pin, 'PLAN_DELTA')
    expected = {'schema':'R105B67_PLAN_PROPOSAL_V1', 'source_head':source, 'previous_plan_sha256':old['plan'], 'previous_report_sha256':old['report'], 'plan':q, 'plan_sha256':new['plan'], 'recovery_receipt_sha256':receipt_pin, 'corrected_library_sha256':library_pin, 'consumed_authorization_sha256':authorization_pin, 'public_opening':'BLOCKED', 'independent_acceptance':'PENDING', 'production':'BLOCKED'}
    need(all(hexpin(x) for x in (library_pin, receipt_pin, authorization_pin)) and b == expected, 'REPORT_SCOPE')
    return p, q, {k:v for k,v in b.items() if k != 'plan'}


def assemble(parent, parent_pin, target, old_report, report, old, new, pins):
    """Build a *candidate*, not authority. Private pins must be independently
    obtained from the accepted R105B68 evidence, not derived from untrusted data.
    Original bundle library and original signed historical inputs remain intact.
    """
    pinned(parent, parent_pin)
    need(set(pins) == {'library_before','library_after','b3','module_manifest','receipt','authorization','journal'}, 'PRIVATE_PINS')
    need(all(hexpin(v) for v in pins.values()), 'PRIVATE_PIN_FORMAT')
    _, source = assignment(parent, 'SOURCE_HEAD')
    need(hexpin(source,40) and hexpin(target,40) and source != target, 'SOURCE_HEAD')
    for key in ('plan','report','overlay'):
        need(assignment(parent,key.upper())[1] == old[key], 'PARENT_BINDING')
    p,q,meta = validate_proposal(old_report,report,old,new,source,pins['library_after'],pins['receipt'],pins['authorization'],pins['journal'])
    bundle_node,bundle = assignment(parent,'BUNDLE'); _, names = assignment(parent,'MODULES')
    need(type(bundle) is dict and len(bundle)==25 and type(names) in (list,tuple) and len(set(names))==len(names), 'BUNDLE_SCOPE')
    assets = {k:asset(bundle,k) for k in bundle}
    modules = {n:assets[n+'.py'] for n in names}
    rebound = rebind_modules(modules,old,new,pins['module_manifest'])
    _, embeds = assignment(modules['FR_Finance_R105B11_Vinculacao_Operacional'],'EMBED')
    b3 = asset(embeds,'b3'); pinned(b3,pins['b3'])
    # Original R105B60 library correction is retained verbatim, with an extra
    # exact function appended and a second hash gate at the VM compile boundary.
    libname='R105B20_Biblioteca_Exata.py.txt'
    original = assets[libname]
    # Read the existing literal STATUS replacement from the pinned parent, not
    # from the running VM. Verify the resulting bytes against the reviewed pin.
    fn = [n for n in ast.parse(parent).body if isinstance(n,ast.FunctionDef) and n.name=='reviewed_library']
    need(len(fn)==1, 'LIBRARY_FUNCTION')
    literals = {n.targets[0].id:ast.literal_eval(n.value) for n in fn[0].body if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and n.targets[0].id in ('old','new')}
    need(set(literals)=={'old','new'} and all(type(v) is bytes and re.fullmatch(b"STATUS='[0-9a-f]{64}'\n",v) for v in literals.values()), 'DPKG_LITERAL')
    before = once(original,literals['old'],literals['new'])
    fixed = fix_library(before,b3,pins['library_before'],pins['b3'],pins['library_after'])
    updated=dict(bundle)
    for n in names:
        if rebound[n] != modules[n]:
            updated[n+'.py']=(base64.b64encode(zlib.compress(rebound[n],9)).decode('ascii'),sha(rebound[n]))
    need({k for k in updated if updated[k]!=bundle[k]} == {n+'.py' for n in NAMES}, 'BUNDLE_DELTA')
    raw=replace_node(parent,bundle_node,('BUNDLE='+repr(updated)).encode('ascii'))
    for key in ('plan','report','overlay'):
        raw=once(raw,(key.upper()+"='"+old[key]+"'\n").encode(),(key.upper()+"='"+new[key]+"'\n").encode())
    raw=once(raw,("SOURCE_HEAD='"+source+"'\n").encode(),("SOURCE_HEAD='"+target+"'\n").encode())
    need(raw.count(b'frfinance-r105b60-owner-trust.json')==3,'TRUST_PATH_COUNT')
    raw=raw.replace(b'frfinance-r105b60-owner-trust.json',b'frfinance-r105b69-owner-trust.json')
    for suffix in (b'EXECUTION_MANIFEST_V1',b'OWNER_TECHNICAL_ACCEPTANCE_V1',b'OWNER_SPECIFIC_OPENING_V1'):
        raw=once(raw,b'FR_FINANCE_R105B60_'+suffix,b'FR_FINANCE_R105B69_'+suffix)
    f=[n for n in ast.parse(raw).body if isinstance(n,ast.FunctionDef) and n.name=='reviewed_library'][0]
    fnraw=ast.get_source_segment(raw.decode('utf8'),f).encode('utf8')
    need(pins['library_before'].encode() in fnraw,'OLD_LIBRARY_GUARD')
    tail=("    result=result+b'\\n'+"+repr(WRITE_NEW)+"\n    need(sha(result)=="+repr(pins['library_after'])+",'WRITE_NEW_LIBRARY_PIN')\n    return result").encode('ascii')
    raw=replace_node(raw,f,once(fnraw,b'    return result',tail))
    v=[n for n in ast.parse(raw).body if isinstance(n,ast.FunctionDef) and n.name=='validate_rebound_report']
    need(len(v)==1,'REPORT_FUNCTION')
    body=("def validate_rebound_report(raw):\n"
          "    need(sha(raw)=="+repr(old['report'])+",'HISTORICAL_REPORT_PIN')\n"
          "    r=parse(raw);need(canonical(r)==raw,'HISTORICAL_REPORT_CANONICAL')\n"
          "    p=dict(r['plan']);need(sha(canonical(p))=="+repr(old['plan'])+" and p['head']==HEAD and p['runtime_journal_sha256']=="+repr(p['runtime_journal_sha256'])+",'HISTORICAL_PLAN_PIN')\n"
          "    p['runtime_journal_sha256']="+repr(pins['journal'])+"\n"
          "    need(sha(canonical(p))==PLAN,'REBOUND_PLAN_PIN')\n"
          "    need(sha(canonical(dict("+repr(meta)+",plan=p)))==REPORT,'REBOUND_REPORT_PIN')\n"
          "    return p\n").encode('ascii')
    raw=replace_node(raw,v[0],body)
    raw=once(raw,("'reviewed_library_sha256':'"+pins['library_before']+"',").encode(),("'reviewed_library_sha256':'"+pins['library_after']+"',").encode())
    raw=once(raw,("'runtime_journal_sha256':'"+p['runtime_journal_sha256']+"',").encode(),("'runtime_journal_sha256':'"+pins['journal']+"',").encode())
    fields={'r105b69_parent_sha256':parent_pin,'recovery_receipt_sha256':pins['receipt'],'consumed_authorization_sha256':pins['authorization'],'module_manifest_sha256':pins['module_manifest'],'prior_overlay_sha256':new['prior_overlay']}
    anchor=b"'previous_review_sha256':PREVIOUS_REVIEW_SHA256,"
    raw=once(raw,anchor,anchor+''.join(repr(k)+':'+repr(v)+',' for k,v in fields.items()).encode('ascii'))
    need(len(raw)<=MAX,'CANDIDATE_SIZE'); compile(raw,'<private candidate>', 'exec')
    return raw, fixed
