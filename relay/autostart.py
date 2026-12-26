"""One opt-in launchd job. The manager and the installed worker share a lock."""
from contextlib import contextmanager, nullcontext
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
from xml.parsers.expat import ExpatError

LABEL = 'local.tailnet-kit.awg-autostart'
SERVICE = 'AmneziaVPN-service'
TOOLS = Path('/Library/PrivilegedHelperTools')
DAEMONS = Path('/Library/LaunchDaemons')
HELPER = TOOLS / (LABEL + '.py')
SCRIPT = TOOLS / (LABEL + '.sh')
PLIST = DAEMONS / (LABEL + '.plist')
LOCK = TOOLS / ('.' + LABEL + '.lock')
MAGIC = (LABEL + ':').encode('ascii')
UUID = r'[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}'
APP = DAEMONS / 'AmneziaVPN.plist'
BIN = Path('/Applications/AmneziaVPN.app/Contents/MacOS') / SERVICE
APP_DIRS = list(BIN.parents)[:3]
OWNER = 0


class Refusal(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Refusal(reason)


def command(*args):
    return subprocess.run(list(map(str, args)), timeout=15, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, env={'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LC_ALL': 'C'})


def ctl(*args):
    return command('/bin/launchctl', *args)


def directory(path):
    st = path.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == OWNER and not st.st_mode & 0o022, 'directory')


def regular(st, mode=None):
    require(stat.S_ISREG(st.st_mode) and st.st_uid == OWNER and st.st_nlink == 1
            and not st.st_mode & 0o7022 and (mode is None or stat.S_IMODE(st.st_mode) == mode), 'file')


@contextmanager
def locked():
    # Never unlink a live lock: another process could otherwise lock a new inode.
    directory(LOCK.parent)
    try:
        LOCK.lstat()
    except FileNotFoundError:
        publish(LOCK, MAGIC + b'0' * 8 + b'-0000-0000-0000-000000000000', 0o600)
    fd = os.open(LOCK, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        regular(os.fstat(fd), 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stamp = os.read(fd, len(MAGIC) + 37)
        require(stamp.startswith(MAGIC) and re.fullmatch(UUID, stamp[len(MAGIC):].decode('ascii')), 'lock')
        yield fd, stamp[len(MAGIC):]
    finally:
        os.close(fd)


def plist():
    return plistlib.dumps(dict(Label=LABEL, RunAtLoad=True, ProgramArguments=['/bin/sh', str(SCRIPT)]))


@contextmanager
def installation_guard():
    # upgrade.sh holds an exclusive flock on this same directory until after merge.
    # Use a distinct inode from the worker lock: the upgrader has no root access.
    directory(HELPER.parent)
    fd = os.open(HELPER.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def legacy_payload():
    # Only PR #11's exact pre-release pair. Never source or run the old script.
    directory(SCRIPT.parent)
    require(not os.path.lexists(HELPER), 'mixed versions')
    st = SCRIPT.lstat()
    regular(st, 0o755)
    require(st.st_size <= 4096, 'legacy size')
    script = SCRIPT.read_bytes()
    require(hashlib.sha256(script).hexdigest() ==
            'b7b3ca6474e286b29f016c223f20c6c179c28c8665a7cb42f3efae279d0354a5', 'legacy script')
    xml = '\n'.join(['<?xml version="1.0" encoding="UTF-8"?>',
                     '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
                     '<plist version="1.0">', '<dict>', '<key>Label</key>', f'<string>{LABEL}</string>',
                     '<key>ProgramArguments</key>', '<array>', '<string>/bin/sh</string>',
                     f'<string>{SCRIPT}</string>', '</array>', '<key>RunAtLoad</key>', '<true/>',
                     '<key>StartInterval</key>', '<integer>60</integer>', '</dict>', '</plist>', ''])
    return {SCRIPT: (script, 0o755), PLIST: (xml.encode(), 0o644)}


def payload():
    source = Path(__file__)
    return {HELPER: (source.read_bytes(), 0o644),
            SCRIPT: (source.with_name('awg-autostart-job.sh').read_bytes(), 0o755),
            PLIST: (plist(), 0o644)}


def matches(path, data, mode):
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    regular(st, mode)
    require(st.st_size == len(data) and path.read_bytes() == data, 'foreign')
    return True


def loaded():
    result = ctl('print', 'system/' + LABEL)
    if result.returncode == 113:
        return False
    require(result.returncode == 0, 'launchctl print')
    # Refuse unknown launchctl formats; never boot out by label alone.
    text = result.stdout
    require(re.findall(r'^\tpath = (.*)$', text, re.M) == [str(PLIST)]
            and re.findall(r'^\tprogram = (.*)$', text, re.M) == ['/bin/sh']
            and re.findall(r'^\targuments = \{\n(.*?)^\t\}$', text, re.M | re.S)
            == ['\t\t/bin/sh\n\t\t%s\n' % SCRIPT], 'registration')
    return True


def inspect(files):
    for parent in {path.parent for path in files}:
        directory(parent)
    present = [matches(path, *spec) for path, spec in files.items()]
    require(all(present) or not any(present), 'partial')
    active = loaded()
    require(not active or all(present), 'orphan')
    return all(present), active


def publish(path, data, mode):
    # Publish complete bytes without clobbering a file created after preflight.
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.' + LABEL) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fchmod(tmp.fileno(), mode)
        os.fsync(tmp.fileno())
        os.link(tmp.name, path)


def discard(files):
    require(all(matches(path, *spec) for path, spec in files.items()), 'changed')
    for path in reversed(files):  # remove the plist first
        path.unlink()


def remove(files):
    present, active = inspect(files)
    if active:
        result = ctl('bootout', 'system/' + LABEL)
        require(not loaded() and result.returncode == 0, 'bootout')
    if present:
        discard(files)


def install(files):
    created = {}
    try:
        for path, spec in files.items():
            publish(path, *spec)
            created[path] = spec
    except OSError:
        if created and not loaded():
            discard(created)
        raise
    try:
        result = ctl('bootstrap', 'system', PLIST)
        require(result.returncode == 0 and inspect(files) == (True, True), 'bootstrap')
    except (OSError, subprocess.SubprocessError, ValueError, Refusal):
        # Failure can still leave a loaded job. Unknown state retains evidence.
        remove(created)
        raise


def vendor_allowed():
    # This is NOT a query of Background Task Management. Never enable a label.
    policy = ctl('print-disabled', 'system')
    rows = [s.strip() for s in policy.stdout.splitlines() if '"' + SERVICE + '"' in s]
    require(policy.returncode == 0 and rows == ['"' + SERVICE + '" => enabled'], 'launchd policy')


class UniqueKeys(dict):
    def __setitem__(self, key, value):
        require(key not in self, 'duplicate plist key')
        super().__setitem__(key, value)


def verify_vendor():
    directory(APP.parent)
    regular(APP.lstat())
    for path in APP_DIRS:
        directory(path)
    executable = BIN.lstat()
    regular(executable)
    require(executable.st_mode & stat.S_IXUSR, 'service not executable')
    # Reject additional program arguments, environment variables and other keys.
    expected = dict(Label=SERVICE, ProgramArguments=[str(BIN)], GroupName='amnvpn',
                    RunAtLoad=True, KeepAlive=True)
    require(APP.stat().st_size <= 65536, 'plist size')
    value = plistlib.loads(APP.read_bytes(), dict_type=UniqueKeys)
    require(value == expected and value['RunAtLoad'] is True and value['KeepAlive'] is True, 'AmneziaVPN.plist')
    requirement = ('anchor apple generic and identifier "AmneziaVPN-service" '
                   'and certificate leaf[subject.OU] = "X7UJ388FXK"')
    require(command('/usr/bin/codesign', '--verify', '--strict', '-R=' + requirement, BIN).returncode == 0,
            'AmneziaVPN signature')
    vendor_allowed()


def vendor_loaded():
    rc = ctl('print', 'system/' + SERVICE).returncode
    require(rc in (0, 113), 'AmneziaVPN state')
    return rc == 0


# Never put vendor output, paths, exception text or full boot IDs in diagnostics.
LOG_LIMIT = 4096
LOG_LINE = re.compile(rb'[0-9a-fA-F]{8} (?:loaded|bootstrapped|skipped: installation|'
                      rb'refused: (?:policy|signature|plist|state|bootstrap|files|timeout|system))\n')
ERRORS = (OSError, subprocess.SubprocessError, ValueError, Refusal, ExpatError,
          plistlib.InvalidFileException, OverflowError, TypeError, RecursionError, IndexError)


def boot_log(entry=None):
    # Writers already hold the boot lock. Reject links, bad modes and unknown
    # content before appending or rolling over. A log failure cannot permit a retry.
    path = LOCK.with_suffix('.log')
    try:
        directory(path.parent)
        flags = os.O_NOFOLLOW | os.O_NONBLOCK
        created = False
        try:
            regular(path.lstat(), 0o600)
        except FileNotFoundError:
            if entry is None:
                return None
            flags |= os.O_CREAT | os.O_EXCL
            created = True
        fd = os.open(path, flags | (os.O_RDONLY if entry is None else os.O_RDWR | os.O_APPEND), 0o600)
        try:
            st = os.fstat(fd)
            regular(st, 0o600)
            require(st.st_size <= LOG_LIMIT, 'log size')
            data = os.read(fd, LOG_LIMIT + 1)
            lines = data.splitlines(keepends=True)
            require(len(data) == st.st_size and (created or lines)
                    and all(LOG_LINE.fullmatch(line) for line in lines), 'log format')
            if entry is None:
                return lines[-1].decode('ascii').strip()
            line = (entry + '\n').encode('ascii')
            require(LOG_LINE.fullmatch(line), 'log record')
            if len(data) + len(line) > LOG_LIMIT:
                os.ftruncate(fd, 0)
            require(os.write(fd, line) == len(line), 'log write')
        finally:
            os.close(fd)
    except (OSError, Refusal):
        return None


def refusal_code(exc):
    if isinstance(exc, Refusal):
        return {'AmneziaVPN signature': 'signature', 'launchd policy': 'policy',
                'AmneziaVPN state': 'state', 'AmneziaVPN bootstrap': 'bootstrap',
                'AmneziaVPN.plist': 'plist', 'duplicate plist key': 'plist',
                'plist size': 'plist'}.get(str(exc), 'files')
    if isinstance(exc, subprocess.TimeoutExpired):
        return 'timeout'
    if isinstance(exc, (OSError, subprocess.SubprocessError)):
        return 'system'
    return 'plist'


def start_vendor():
    if vendor_loaded():
        return 'loaded'
    verify_vendor()
    if vendor_loaded():
        return 'loaded'
    result = ctl('bootstrap', 'system', APP)
    require(result.returncode == 0 and vendor_loaded(), 'AmneziaVPN bootstrap')
    return 'bootstrapped'


def boot():
    require(Path(__file__) == HELPER, 'installed worker only')
    with locked() as (fd, last):
        directory(HELPER.parent)
        directory(PLIST.parent)
        regular(HELPER.lstat(), 0o644)
        regular(SCRIPT.lstat(), 0o755)
        require(matches(PLIST, plist(), 0o644) and loaded(), 'inactive')
        info = command('/usr/sbin/sysctl', '-n', 'kern.boottime')
        match = re.match(r'^\{\s*sec = (\d+),', info.stdout)
        require(info.returncode == 0 and match, 'boot time')
        start = int(match.group(1))
        # FileVault can delay the first RunAtLoad arbitrarily. Use the boot ID,
        # not wall-clock elapsed time, to limit the number of attempts.
        session = command('/usr/sbin/sysctl', '-n', 'kern.bootsessionuuid')
        key = session.stdout.strip()
        require(session.returncode == 0 and re.fullmatch(UUID, key), 'boot session')
        if key.encode('ascii') == last:
            return
        if HELPER.stat().st_mtime >= start:
            boot_log(key[:8] + ' skipped: installation')
            return  # installation also triggers RunAtLoad
        # Consume this boot even on a skip or failure. Never supervise manual stops.
        require(os.pwrite(fd, key.encode('ascii'), len(MAGIC)) == 36, 'mark boot')
        os.fsync(fd)
        try:
            outcome = start_vendor()
        except ERRORS as exc:
            boot_log(key[:8] + ' refused: ' + refusal_code(exc))
            raise
        boot_log(key[:8] + ' ' + outcome)


def manage(op, preview, ru):
    if preview:
        try:
            regular(LOCK.lstat(), 0o600)
        except FileNotFoundError:
            pass
    if op == 'remove-legacy':
        with nullcontext() if preview else locked():
            old = legacy_payload()
            require(inspect(old)[0], 'legacy pair')
            if preview:
                print('План без изменений: remove-legacy' if ru else 'Preview only: remove-legacy')
            else:
                remove(old)
                print('Старая задача снята.' if ru else 'Legacy job removed.')
        return
    files = payload()
    if op == 'check-compatible':
        inspect(files)
        return
    if op == 'check-absent':
        if inspect(files)[0]:
            print('Обнаружены файлы автозапуска.' if ru else 'Autostart files present.', file=sys.stderr)
            return 3  # a verified kit job, not an ambiguous probe failure
        return 0
    # Avoid creating persistent state when uninstalling an unused component.
    if op == 'remove' and not preview and inspect(files) == (False, False):
        try:
            LOCK.lstat()
        except FileNotFoundError:
            print('Автозапуск отсутствует.' if ru else 'Autostart job absent.')
            return
    with nullcontext() if preview or op == 'status' else locked():
        present, active = inspect(files)
        if op == 'status':
            if ru:
                print('Автозапуск: загружен' if active else 'Автозапуск: не загружен')
            else:
                print('Autostart job: loaded' if active else 'Autostart job: not loaded')
            if present and os.geteuid() == OWNER:
                record = boot_log()
                if record:
                    print('Последняя запись:' if ru else 'Last record:', record)
                else:
                    print('Нет доступной записи.' if ru else 'No record available.')
            elif present:
                # The hint is typed with sudo, which resets the environment: the language travels in the command line.
                print('Журнал: sudo KIT_LANG=ru sh awg-autostart.sh status' if ru else 'Log: sudo KIT_LANG=en sh awg-autostart.sh status')
            if present and not active:
                print('Файлы остались на диске.' if ru else 'Files remain on disk.')
            return
        if op == 'install':
            require(not present or active, 'unloaded: remove first')
            verify_vendor()
        if preview:
            print('План без изменений:' if ru else 'Preview only:', op if present == (op == 'remove') else 'no-op')
        elif op == 'install':
            if not present:
                install(files)
            print('Автозапуск зарегистрирован.' if ru else 'Autostart job registered.')
        else:
            remove(files)
            print('Автозапуск отсутствует.' if ru else 'Autostart job absent.')


def main(argv):
    ru = argv[:1] == ['ru']
    args = argv[1:]
    worker = argv == ['--boot']
    read_only = args in (['status'], ['check-absent'], ['check-compatible'])
    change = args[:1] in (['install'], ['remove'], ['remove-legacy']) and args[1:] in ([], ['--dry-run'])
    if not worker and not read_only and not change:
        help_only = args in (['-h'], ['--help'])
        print('Использование:' if ru else 'Usage:', 'sh awg-autostart.sh {install|remove|remove-legacy} [--dry-run] | status',
              file=sys.stdout if help_only else sys.stderr)
        return 0 if help_only else 2
    try:
        require(sys.platform == 'darwin', 'macOS')
        if worker or (not read_only and len(args) == 1):
            require(os.geteuid() == OWNER, 'sudo')
        if worker:
            boot()
        else:
            with installation_guard() if args[:1] == ['install'] else nullcontext():
                return manage(args[0], len(args) == 2, ru) or 0
        return 0
    except ERRORS as exc:
        print('Отказ. Проверьте файлы и launchd:' if ru else 'Refused. Check files and launchd:',
              str(exc) if isinstance(exc, Refusal) else type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    if sys.argv[1:] == ['--lock-upgrade']:
        # fd 9 belongs to the calling shell. flock persists until it closes the fd.
        try:
            require(stat.S_ISDIR(os.fstat(9).st_mode), 'lock directory')
            fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, Refusal):
            sys.exit(2)
        sys.exit(0)
    sys.exit(main(sys.argv[1:]))
