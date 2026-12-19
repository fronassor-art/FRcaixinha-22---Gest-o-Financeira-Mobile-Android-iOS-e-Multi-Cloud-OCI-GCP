#!/usr/bin/env python3
"""R63: compose protected schema with a newer data-only capture.

No operational CLI, DB connection, SSH, authorization, or receipt here.
A future authenticated E6 supervisor must own the exact protected archive,
all capture hashes, read-only freshness checks, transaction and isolation.
Never execute SQL or DDL from the newer (less protected) archive.
"""
from collections import Counter
import frfinance_m18_15_f3b4_backup as b
import frfinance_m18_15_f3b4_r15 as data
import frfinance_m18_15_f3b4_r19 as typed
import frfinance_m18_15_f3b4_r21 as retained
import frfinance_m18_15_f3b4_r3 as r3

ALLOWED=frozenset(("auth_login_proofs","notification_inbox","sessions"))
req=b.req

def plan(reference,protected,fresh):
    """Compare parsed fingerprints, preserving all historical security gates."""
    retained.content(reference,protected)
    a,p,z=map(b.parse,(reference,protected,fresh))
    req(a["context"]==z["context"] and a["catalog"]==z["catalog"],
        "R63_SOURCE_CATALOG_DRIFT")
    req(a["sequences"]==z["sequences"]==p["sequences"],"R63_SEQUENCE_DRIFT")
    req(set(a["data"])==set(z["data"])==set(p["data"]),"R63_TABLE_SCOPE")
    changed={n for n in a["data"] if a["data"][n]!=z["data"][n]}
    req(bool(changed) and changed<=ALLOWED,"R63_UNAPPROVED_DATA_DRIFT")
    return frozenset(changed)

def field(value):
    if value is None:return br"\N"
    req(type(value) is bytes and b"\0" not in value,"R63_FIELD")
    try:value.decode("utf-8","strict")
    except UnicodeError:raise b.Blocked("R63_UTF8") from None
    # No raw tabs, newlines, backslashes or psql metacommands survive.
    # PostgreSQL COPY text accepts fixed-width two-digit hex escapes.
    return b"".join(b"\\x%02x"%x for x in value)

def parse_header(line):
    m=data.COPY.fullmatch(line)
    req(m is not None,"R63_COPY_HEADER")
    return data.name(m[1]),tuple(data.name(v) for v in m[2].split(b", "))

def compose(template,old_tables,old_seq,new_tables,new_seq,changed):
    """Replace only reviewed COPY blocks; preserve every other template byte.

    template must be pg_restore --clean --if-exists --file=- output from
    the authenticated protected archive, never from the fresh archive.
    old/new tables are independently parsed data-only output (R15).
    """
    req(type(template) is bytes and 0<len(template)<=b.MAX_DUMP
        and template.endswith(b"\n"),"R63_TEMPLATE")
    req(type(changed) is frozenset and bool(changed) and changed<=ALLOWED
        and changed<=set(old_tables),"R63_CHANGE_SCOPE")
    req(set(old_tables)==set(new_tables) and old_seq==new_seq,"R63_ARCHIVE_SCOPE")
    for n,(cols,rows) in old_tables.items():
        req(cols==new_tables[n][0],"R63_COLUMNS")
        # Fail closed on unexpected representation drift outside the scope.
        if n not in changed:
            req(Counter(rows)==Counter(new_tables[n][1]),"R63_UNCHANGED_COPY")
    output=bytearray();seen=set();positions={};active=None;original=[]
    def append(raw):
        req(len(output)+len(raw)<=b.MAX_DUMP,"R63_OUTPUT_LIMIT")
        output.extend(raw)
    for line in template[:-1].split(b"\n"):
        if active is not None:
            if line==br"\.":
                cols,rows=old_tables[active]
                req(Counter(original)==Counter(rows),"R63_TEMPLATE_DATA")
                if active in changed:
                    for row in new_tables[active][1]:
                        req(len(row)==len(cols),"R63_ROW_WIDTH")
                        append(b"\t".join(field(v) for v in row)+b"\n")
                append(line+b"\n");active=None;original=[]
            else:
                row=tuple(data.field(v) for v in line.split(b"\t"))
                req(len(row)==len(old_tables[active][0]),"R63_ROW_WIDTH")
                original.append(row)
                req(len(original)<=len(old_tables[active][1]),"R63_TEMPLATE_ROW_COUNT")
                if active not in changed:append(line+b"\n")
            continue
        if data.COPY.fullmatch(line):
            n,cols=parse_header(line)
            req(n in old_tables and n not in seen and cols==old_tables[n][0],
                "R63_TEMPLATE_SCOPE")
            seen.add(n);active=n
        else:
            m=data.SEQ.fullmatch(line)
            if m:
                n=data.name(m[1])
                req(n not in positions,"R63_DUP_SEQUENCE")
                positions[n]=(int(m[2]),m[3]==b"true")
            elif line.startswith(b"COPY ") or line.startswith(b"SELECT pg_catalog.setval("):
                raise b.Blocked("R63_UNSUPPORTED_DATA_STATEMENT")
        append(line+b"\n")
    req(active is None and seen==set(old_tables) and positions==old_seq,
        "R63_TEMPLATE_COVERAGE")
    return bytes(output)

def verified_copy_tables(old,oseq,new,nseq,changed,protected,fresh,metadata,
                         typed_query,guard,*,oracle):
    """Prove both archives using PostgreSQL's types and pinned reports.

    R19's historical inventory preflight is specific to the old R7A capture.
    Reuse its temporary-table SQL and exact row-fingerprint verifier, not
    that inventory. The caller owns the authenticated private overlay.
    Never normalize values by guessing types in Python; keep protected COPY
    bytes for unchanged tables, fresh bytes only for the approved delta.
    """
    data.coverage(old,oseq,protected)
    data.coverage(new,nseq,fresh)
    req(oseq==nseq and set(old)==set(new)==set(metadata),"R63_TYPED_SCOPE")
    actual_changed=frozenset(n for n in old if protected["data"][n]!=fresh["data"][n])
    req(type(changed) is frozenset and bool(changed) and changed<=ALLOWED
        and changed==actual_changed,"R63_TYPED_CHANGE_SCOPE")
    for n in old:
        cols=tuple(c[0] for c in metadata[n]["columns"] if not c[1])
        req(old[n][0]==new[n][0]==cols,"R63_TYPED_COLUMNS")
    # Verify EVERY table on both sides, even when bytes already match.
    # R19 executes only pg_temp reconstruction and ROLLBACK with row_security
    # on, canonical UTC/type settings and exact aggregate hash comparison.
    for tables,report in ((old,protected),(new,fresh)):
        guard()
        raw=typed_query(typed.build_sql(tables,metadata,oracle=oracle))
        typed.verify_rows(raw,report)
        guard()
    return {n:(new[n] if n in changed else old[n]) for n in old}

def verify_result(protected,fresh,actual):
    p,z,a=map(b.parse,(protected,fresh,actual))
    req(a["context"]==p["context"] and a["catalog"]==p["catalog"],
        "R63_POST_PROTECTED_CATALOG")
    req(a["data"]==z["data"] and a["sequences"]==z["sequences"],
        "R63_POST_FRESH_CONTENT")

def rehearse(reference,protected,fresh,protected_archive,fresh_archive,
             extract,render_protected,read_report,restore,guard,*,read_metadata,typed_query):
    """Callback engine for isolated tests / future E6 supervisor only.

    restore must run the composed script in one transaction, with psql -X,
    ON_ERROR_STOP, no disabling triggers/RLS or persistent role changes.
    The caller discards the isolated overlay on any failure.
    """
    changed=plan(reference,protected,fresh)
    guard()
    r3.protection_preflight(protected,read_report())
    req(not any(b.compare(protected,read_report()).values()),
        "R63_INITIAL_PROTECTED_DRIFT")
    old,oseq=extract(protected_archive);new,nseq=extract(fresh_archive)
    p,z=b.parse(protected),b.parse(fresh)
    guard()
    live,metadata,role=read_metadata()
    req(live==p and role["name"]=="frc_ai_owner"
        and all(m["rls"] and m["force"] for m in metadata.values()),
        "R63_TYPED_PROTECTED_BASELINE")
    verified=verified_copy_tables(old,oseq,new,nseq,changed,p,z,metadata,
        typed_query,guard,oracle=True)
    # The strict byte comparator still sees the protected unchanged bytes.
    # Only independently proven changed data is taken from fresh.
    script=compose(render_protected(protected_archive),old,oseq,verified,nseq,changed)
    guard()
    req(not any(b.compare(protected,read_report()).values()),"R63_PRE_RESTORE_DRIFT")
    restore(script)
    guard()
    verify_result(protected,fresh,read_report())
    guard()
    return {"changed_tables":len(changed),"protected_catalog":"EXACT",
            "current_content":"EXACT","production":"BLOCKED"}

if __name__=="__main__":
    raise SystemExit("R63_NO_OPERATIONAL_CLI")
