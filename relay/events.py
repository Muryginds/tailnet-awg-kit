"""Optional macOS event observer. The existing launchd job remains the only writer."""
from contextlib import contextmanager, ExitStack
import ctypes as c
import fcntl
import hashlib
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import sys
import tempfile
import time
from xml.parsers.expat import ExpatError

LABEL = 'local.tailnet-kit.events'
TARGET = 'local.tailnet-kit.relays'
HELPER = Path('/Library/PrivilegedHelperTools') / (LABEL + '.py')
PLIST = Path('/Library/LaunchDaemons') / (LABEL + '.plist')
RELAY = HELPER.with_name(TARGET + '.py')
JOB = PLIST.with_name(TARGET + '.plist')
MANAGER = Path('/var/run') / (TARGET + '.manage')
OWNER = 0
PATTERNS = ('^State:/Network/Global/IPv4$',
            '^State:/Network/Interface/en[0-9]+/(AirPort|Link|IPv4)$',
            '^State:/Network/Service/[^/]+/(IPv4|DHCP)$',
            '^State:/IOKit/SystemPowerCapabilities$')  # supplemental, not a public wake guarantee
ERRORS = (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError, OverflowError,
          RecursionError, ExpatError, plistlib.InvalidFileException, subprocess.SubprocessError, c.ArgumentError)


def require(ok):
    if not ok:
        raise ValueError('unconfirmed state')


class Pending:
    """One slot: 3 s of quiet, at most 12 s to batch, at least 30 s between attempts."""
    def __init__(self):
        self.due = None
        self.limit = self.allowed = 0

    def note(self, now):
        if self.due is None:
            self.limit = now + 12
        self.due = max(self.allowed, min(now + 3, self.limit))

    def take(self, now):
        if self.due is None or now < self.due:
            return False
        self.due = None
        self.allowed = now + 30
        return True


def loop(wait, dispatch, clock=time.monotonic, wall=time.time):
    pending = Pending()
    retries = 0
    offset = wall() - clock()
    while True:
        delay = 10 if pending.due is None else min(10, max(0.001, pending.due - clock()))
        changed = wait(delay)
        now = clock()
        sample = wall() - now
        # A sleep gap on clocks that pause during sleep. Wall-clock corrections can
        # also cause one harmless check; never use wall time for rate limiting.
        if changed or sample - offset >= 2:
            pending.note(now)
            retries = 3
        offset = sample
        if pending.take(now):
            # None means a verified, already-running worker. Never retry a failure
            # or an ambiguous launch. A new signal gets its own bounded allowance.
            if dispatch() is None and retries:
                retries -= 1
                pending.note(clock())


def bind(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.argtypes = args
    fn.restype = result
    return fn


@contextmanager
def subscribe():
    """A single-threaded SCDynamicStore source. Never copy key values or log keys."""
    cf = c.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    sc = c.CDLL('/System/Library/Frameworks/SystemConfiguration.framework/SystemConfiguration')
    ptr = c.c_void_p
    mode = ptr.in_dll(cf, 'kCFRunLoopDefaultMode')
    runloop = bind(cf, 'CFRunLoopGetCurrent', ptr)()
    require(mode.value and runloop)
    run = bind(cf, 'CFRunLoopRunInMode', c.c_int32, ptr, c.c_double, c.c_ubyte)
    release = bind(cf, 'CFRelease', None, ptr)
    string = bind(cf, 'CFStringCreateWithCString', ptr, ptr, c.c_char_p, c.c_uint32)
    array = bind(cf, 'CFArrayCreate', ptr, ptr, c.POINTER(ptr), c.c_long, ptr)
    callback = c.CFUNCTYPE(None, ptr, ptr, ptr)
    fired = False

    @callback
    def notify(store, keys, info):
        nonlocal fired
        fired = True

    def wait(seconds):
        nonlocal fired
        fired = False
        require(run(mode, seconds, 1) in (3, 4))  # timeout or handled source
        return fired

    with ExitStack() as stack:
        def keep(value):
            require(value)
            stack.callback(release, value)
            return value

        name = keep(string(None, LABEL.encode(), 0x08000100))
        items = [keep(string(None, p.encode(), 0x08000100)) for p in PATTERNS]
        # NULL callbacks: the strings stay alive until after the array is released.
        patterns = keep(array(None, (ptr * len(items))(*items), len(items), None))
        store = keep(bind(sc, 'SCDynamicStoreCreate', ptr, ptr, ptr, callback, ptr)(None, name, notify, None))
        require(bind(sc, 'SCDynamicStoreSetNotificationKeys', c.c_ubyte, ptr, ptr, ptr)(store, None, patterns))
        source = keep(bind(sc, 'SCDynamicStoreCreateRunLoopSource', ptr, ptr, ptr, c.c_long)(None, store, 0))
        bind(cf, 'CFRunLoopAddSource', None, ptr, ptr, ptr)(runloop, source, mode)
        stack.callback(bind(cf, 'CFRunLoopRemoveSource', None, ptr, ptr, ptr), runloop, source, mode)
        require(bind(cf, 'CFRunLoopContainsSource', c.c_ubyte, ptr, ptr, ptr)(runloop, source, mode))
        yield wait


def ctl(*args):
    return subprocess.run(['/bin/launchctl', *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=5, text=True,
                          env={'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LC_ALL': 'C'})


def read(path, *, allow_missing_parent=False):
    try:
        parent = path.parent.lstat()
    except FileNotFoundError:
        if allow_missing_parent:
            return None
        raise
    require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == OWNER and not parent.st_mode & 0o022)
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    require(stat.S_ISREG(st.st_mode) and st.st_uid == OWNER and stat.S_IMODE(st.st_mode) == 0o644
            and st.st_nlink == 1 and 0 < st.st_size <= 1024 * 1024)
    return path.read_bytes()


def registration(label, path, argv):
    result = ctl('print', 'system/' + label)
    if result.returncode == 113:
        return None
    text = result.stdout
    require(result.returncode == 0 and re.findall(r'^\tpath = (.*)$', text, re.M) == [str(path)]
            and re.findall(r'^\tprogram = (.*)$', text, re.M) == [argv[0]]
            and re.findall(r'^\targuments = \{\n(.*?)^\t\}$', text, re.M | re.S)
            == [''.join('\t\t%s\n' % a for a in argv)])
    states = re.findall(r'^\tstate = (.*)$', text, re.M)
    require(len(states) == 1)
    return states[0]


def target(digest=None):
    code, data = read(RELAY), read(JOB)
    require(code and data)
    pin = hashlib.sha256(hashlib.sha256(code).digest() + data).hexdigest()
    job = plistlib.loads(data)
    args = job['ProgramArguments']
    if digest is None:
        # Only the manager has a source checkout. Pin the verified pair for the worker.
        source = Path(__file__)
        require(code == source.with_name('sync.py').read_bytes())
        expected = plistlib.loads(source.with_name('job.plist').read_bytes())
        require(isinstance(args, list) and all(isinstance(s, str) for s in args))
        require(re.fullmatch(r'auto|en[0-9]+', args[4]))
        extra = args[5:-2]
        if extra[:1] == ['--pf']:
            require(re.fullmatch('utun[0-9]+', extra[1]))
            extra = extra[2:]
        require(extra in ([], ['--adopt-stale']))
        expected['ProgramArguments'][2] = str(RELAY)
        expected['ProgramArguments'][4:5] = args[4:-2]
        require(plistlib.dumps(expected) == plistlib.dumps(job))
    else:
        require(digest == pin)
    state = registration(TARGET, JOB, args)
    require(state is not None)
    return pin, state


def argv(digest):
    require(re.fullmatch('[a-f0-9]{64}', digest))
    return ['/usr/bin/python3', '-I', '-B', str(HELPER), '--watch', digest]


def template(digest):
    return plistlib.dumps(dict(Label=LABEL, ProgramArguments=argv(digest), RunAtLoad=True,
                               KeepAlive=True, ThrottleInterval=60))


def inspect(*, status_only=False):
    code, data = read(HELPER, allow_missing_parent=status_only), read(PLIST)
    if code is None and data is None:
        require(ctl('print', 'system/' + LABEL).returncode == 113)
        return None, None
    require(code == Path(__file__).read_bytes() and data)
    digest = plistlib.loads(data)['ProgramArguments'][-1]
    require(data == template(digest))
    return digest, registration(LABEL, PLIST, argv(digest))


def request(digest):
    try:
        if os.path.lexists(MANAGER) or inspect() != (digest, 'running'):
            return False
        _, state = target(digest)
        if state == 'running':
            return None
        if state != 'not running' or os.path.lexists(MANAGER):
            return False
        # No -k, no arbitrary label, no arguments derived from a notification.
        return ctl('kickstart', 'system/' + TARGET).returncode == 0
    except ERRORS:
        return False  # independent RunAtLoad/WatchPaths/StartInterval remain in force


def publish(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.' + LABEL) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fchmod(tmp.fileno(), 0o644)
        os.fsync(tmp.fileno())
        os.link(tmp.name, path)


def disable():
    digest, state = inspect()
    if digest is None:
        return
    if state is not None:
        require(ctl('bootout', 'system/' + LABEL).returncode == 0)
    require(inspect() == (digest, None))
    PLIST.unlink()
    HELPER.unlink()


def enable():
    # manage.sh runs the checked snapshot inside its private directory, not the
    # writable checkout. Refuse direct installation from any other location.
    source = MANAGER / 'events.py'
    require(Path(__file__) == source and stat.S_IMODE(MANAGER.lstat().st_mode) == 0o700)
    code = read(source)
    require(code)
    # The shell holds the relay manager lock. Also exclude upgrade across publication.
    fd = os.open(HELPER.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        installed, state = inspect()
        digest, _ = target()
        if installed is not None:
            require(installed == digest and state == 'running')
            return
        with subscribe() as wait:
            wait(0.01)  # exercise subscription before publishing any startup file
        require(read(source) == code)
        publish(HELPER, code)
        try:
            publish(PLIST, template(digest))
        except OSError:
            if read(HELPER) == code and read(PLIST) is None and ctl('print', 'system/' + LABEL).returncode == 113:
                HELPER.unlink()
            raise
        try:
            require(ctl('bootstrap', 'system', str(PLIST)).returncode == 0)
            for _ in range(10):
                if inspect() == (digest, 'running'):
                    return
                time.sleep(0.2)
            raise ValueError('pending')
        except ERRORS:
            disable()
            raise
    finally:
        os.close(fd)


def main(args):
    ru = args[1:] == ['ru']
    try:
        require(sys.platform == 'darwin' and len(args) == 2)
        action, value = args
        if action == 'observe':
            try:
                with subscribe() as wait:
                    print('Наблюдение без изменений. Ctrl+C — остановить (шаг ожидания до 0,5 с).' if ru else
                          'Read-only observation. Ctrl+C to stop (wait intervals up to 0.5 s).', flush=True)

                    def report():
                        print('Проверка запланирована' if ru else 'Would request sync', flush=True)
                        return True

                    # Return to Python frequently for SIGINT, only in interactive mode.
                    loop(lambda seconds: wait(min(seconds, 0.5)), report)
            except KeyboardInterrupt:
                print('Наблюдение завершено' if ru else 'Observation stopped', flush=True)
                return 130
        elif action == 'status':
            digest, state = inspect(status_only=True)
            if digest is None:
                print('Наблюдатель не установлен' if ru else 'Observer absent')
            else:
                require(state == 'running' and target()[0] == digest)
                print('Наблюдатель запущен' if ru else 'Observer running')
        else:
            require(os.geteuid() == OWNER)
            if action == '--watch':
                require(Path(__file__) == HELPER and read(PLIST) == template(value))
                with subscribe() as wait:
                    loop(wait, lambda: request(value))
            elif action == 'enable':
                enable()
                print('Наблюдатель запущен' if ru else 'Observer running')
            elif action == 'disable':
                disable()
                print('Наблюдатель не установлен' if ru else 'Observer absent')
            else:
                return 2
        return 0
    except ERRORS:
        print('Не удалось подтвердить состояние наблюдателя и службы. Проверьте файлы и launchd.' if ru else
              'Cannot confirm observer and relay state. Check files and launchd.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
