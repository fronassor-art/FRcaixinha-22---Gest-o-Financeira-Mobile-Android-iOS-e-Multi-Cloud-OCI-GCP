"""Offline source transform. No operational entry point or authority."""
import ast
import hashlib
import json

RUNTIME = 'FR_Finance_R105B10_Runtime'
GUARD = 'FR_Finance_R105B13_Guard_Publico'
PROTOCOL = 'FR_Finance_R105B15_Protocolo'
PINS = {
    RUNTIME: 'ff095ed5895da4478560ce28bd93b77f886e507a1d650dbbd7c6697f7f000c88',
    GUARD: 'a689ab342042760e7a5672f52dfd102c163e3f8ebc481363eb76b0b03053b134',
    PROTOCOL: '882565868916fd7d109ba25217d3e69e1d262eb0947a9a0e2019a04067bd8c63',
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def once(raw, before, after):
    if raw.count(before) != 1:
        raise ValueError('SOURCE_ANCHOR')
    return raw.replace(before, after, 1)


WAIT = '''    def wait_api_ready(self):
        # Observe only: no connection to the socket, no service restart or retry.
        import time, select
        import FR_Finance_R105B13_Guard_Publico as guard
        lib=self.l;clock=lambda:time.clock_gettime(time.CLOCK_BOOTTIME)
        end=clock()+15;fd=None;pid=None;birth=None
        try:
            while True:
                need(clock()<end,'API_READINESS_TIMEOUT')
                u=lib.svc(API)
                need(u.get('ActiveState') in ('active','activating') and u.get('FragmentPath')==str(API_UNIT) and u.get('PrivateNetwork')=='yes' and u.get('Restart')=='no' and not u.get('DropInPaths'),'API_READINESS_UNIT')
                candidate=int(u['MainPID']);need(candidate>1,'API_READINESS_PID')
                if pid is None:
                    pid=candidate;birth=lib.process_start(pid);fd=os.pidfd_open(pid)
                    poller=select.poll();poller.register(fd,select.POLLIN)
                need(candidate==pid and not poller.poll(0) and lib.process_start(pid)==birth,'API_READINESS_PROCESS_DRIFT')
                proc=P('/proc')/str(pid);exe=os.readlink(proc/'exe')
                need(exe in lib.EXEC_TRANSIENT_PATHS or P(exe)==lib.PY.resolve(),'API_READINESS_EXECUTABLE')
                if lib.exists(lib.SOCK):
                    st=lib.SOCK.lstat()
                    need(stat.S_ISSOCK(st.st_mode) and st.st_uid==lib.pwd.getpwnam('frfinance').pw_uid and stat.S_IMODE(st.st_mode) in (0o700,0o600,0o660),'API_READINESS_SOCKET_SCOPE')
                if P(exe)==lib.PY.resolve() and u.get('ActiveState')=='active':
                    need(lib.active(API)==pid,'API_READINESS_IDENTITY')
                    lib.check_private(pid,set())
                    inode=guard.unix_listener(guard.unix_table(proc/'net'),lib.SOCK,guard.socket_inodes(pid),allow_pending=True)
                    if inode is not None:
                        guard.verify_socket(lib,self.peer)
                        need(not poller.poll(0) and lib.process_start(pid)==birth and lib.active(API)==pid and clock()<end,'API_READINESS_FINAL_DRIFT')
                        return
                time.sleep(min(.1,max(0,end-clock())))
        finally:
            if fd is not None:os.close(fd)
'''.encode('ascii')


def transform(modules):
    """Patch three exact modules in a new unsigned candidate; leave others alone."""
    manifest = json.dumps({k:sha(v) for k,v in modules.items()},sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')+b'\n'
    if sha(manifest) != 'cfd1c607edb91f984a73469d3d0fbbfdde6fb1192966df31e6a0e357c48cc5bb':
        raise ValueError('R105B69_MODULE_MANIFEST')
    out=dict(modules)
    for name,pin in PINS.items():
        if type(out[name]) is not bytes or sha(out[name]) != pin:
            raise ValueError('MODULE_PIN')
    raw=out[RUNTIME]
    raw=once(raw,b'    def start_public_pair(self):\n',WAIT+b'    def start_public_pair(self):\n')
    raw=once(raw,b"self.l.system('start',API);self.state='PUBLIC_STARTED'",b"self.l.system('start',API);self.wait_api_ready();self.state='PUBLIC_STARTED'")
    raw=once(raw,b"self.l.system('start',API);self.l.verify_new(peer)",b"self.l.system('start',API);self.wait_api_ready();self.l.verify_new(peer)")
    out[RUNTIME]=raw
    raw=out[GUARD]
    raw=once(raw,b'def unix_listener(raw,expected_path,inodes):',b'def unix_listener(raw,expected_path,inodes,*,allow_pending=False):')
    raw=once(raw,b"    need(len(listeners)==1,'API_UNIX_LISTENER_COUNT');return listeners[0]",b"    if allow_pending is True and not listeners:return None\n    need(len(listeners)==1,'API_UNIX_LISTENER_COUNT');return listeners[0]")
    out[GUARD]=raw
    # Only literal guard identifiers from reviewed source may enter diagnostics.
    # No exception messages, paths, subprocess stderr, or arbitrary strings.
    codes=set()
    for name,raw in out.items():
        for n in ast.walk(ast.parse(raw)):
            if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id in ('need','req') and len(n.args)==2 and isinstance(n.args[1],ast.Constant) and isinstance(n.args[1].value,str):
                code=n.args[1].value
                if code.isascii() and code.replace('_','').isalnum() and code==code.upper() and len(code)<=100:codes.add(code)
    # Additional known codes from the separately pinned library.
    codes.update(('UNIT_ACTIVE_SCOPE','PID_SCOPE','CGROUP_NETNS','API_BINARY','SECRET_ENV','REAL_FLAGS','NETNS_INTERFACE','NETNS_ROUTE','NETNS_PORTS','SOCKET_MODE','SOCKET_ACL','HOST_PORT_GUARD','PG_SERVICE_GUARD','PG_PID'))
    raw=out[PROTOCOL]
    diagnostic=("                request=None\n                try:\n                    request=channel.recv(90);message=self.handle(request)\n                except BaseException as error:\n                    code=error.args[0] if len(error.args)==1 and type(error.args[0]) is str else None\n                    guard=code if type(error).__name__ in ('Blocked','Stop') and code in "+repr(tuple(sorted(codes)))+" else 'UNCLASSIFIED'\n                    op=request.get('op') if type(request) is dict else None\n                    try:self.runtime.event('SESSION_GUARD_FAILED',guard=guard,operation=op if type(op) is str and op in OPS else 'UNKNOWN',session_state=self.state)\n                    except BaseException:pass # Never suppress the original failure or fail-close.\n                    raise\n").encode('ascii')
    out[PROTOCOL]=once(raw,b'                message=self.handle(channel.recv(90))\n',diagnostic)
    for name in PINS:compile(out[name],name,'exec')
    return out
