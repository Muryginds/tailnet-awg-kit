"""Read-only preflight of a pinned kit revision; never unpack arbitrary paths."""
import hashlib
import os
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path

FILES = ('install.sh', 'kit.sh', 'upgrade.sh', 'tools/msg.sh', 'tools/ipv6.py', 'awg-autostart.sh',
         'config.py', 'profile.py', 'relay/manage.sh', 'relay/job.plist', 'relay/sync.py', 'relay/events.py',
         'relay/autostart.py', 'relay/awg-autostart-job.sh', 'tools/upgrade.py')


def preview(root, git, target, conf_dir, dev, pf, *options):
    def run(*args, **kw):
        return subprocess.run(args, check=True, timeout=60, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, **kw).stdout

    def repo(*args):
        return run(git, '-C', root, *args, env=dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_OPTIONAL_LOCKS='0'))

    records = repo('ls-tree', '-rz', target, '--', *FILES)
    blobs = {}
    for record in records.rstrip(b'\0').split(b'\0'):
        meta, name = record.split(b'\t', 1)
        mode, kind, oid = meta.split()
        if kind != b'blob' or mode not in (b'100644', b'100755') or name.decode() not in FILES:
            raise ValueError('not a regular kit file')
        blobs[name.decode()] = oid.decode()
    if blobs.keys() != set(FILES):
        raise ValueError('incomplete kit')
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp).resolve()
        for name, oid in blobs.items():
            path = stage / name
            path.parent.mkdir(exist_ok=True)
            data = repo('cat-file', 'blob', oid)
            path.write_bytes(data)
            if name.endswith('.py'):
                compile(data, name, 'exec')
            elif name.endswith('.sh'):
                run('sh', '-n', path)
            else:
                template = plistlib.loads(data)
                original = plistlib.loads((Path(root) / name).read_bytes())
                if plistlib.dumps(template) != plistlib.dumps(original):
                    raise ValueError('unsupported job')
        # Check release consistency before removing the old service. This does not
        # authenticate the upstream itself: the manager must still be trusted.
        observer = hashlib.sha256((stage / 'relay/events.py').read_bytes()).hexdigest()
        pins = [line for line in (stage / 'relay/manage.sh').read_text().splitlines()
                if line.startswith('observer_sha=')]
        if pins != ['observer_sha=' + observer]:
            raise ValueError('inconsistent observer and manager')
        # The trusted upstream runs as the caller, with the original profile paths and config.
        run('sh', stage / 'install.sh', '--dry-run', '--yes', *options,
            env=dict(os.environ, KIT_CONF_DIR=conf_dir))
        python = sys.executable if os.environ.get('KIT_TEST') == '1' else '/usr/bin/python3'
        run(python, '-I', '-B', stage / 'relay/sync.py', dev, *(['--pf', pf] if pf else []))


def restore_branch(root, git, branch, target, original):
    """Lock the named ref at the fetched SHA before touching the checkout."""
    command = [git, '-C', root]
    env = dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_OPTIONAL_LOCKS='0')

    def repo(*args):
        return subprocess.check_output(command + list(args), env=env, timeout=60)

    if not branch.startswith('refs/heads/') or any(c.isspace() for c in branch):
        raise ValueError('invalid branch')
    for oid in (target, original):
        if len(oid) not in (40, 64) or any(c not in '0123456789abcdef' for c in oid):
            raise ValueError('invalid revision')
    # Git aborts a prepared transaction on EOF. Unlike reset, the update never
    # follows HEAD to a different branch, even if a checkout races the checks.
    with subprocess.Popen(command + ['update-ref', '--no-deref', '--stdin'], env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as tx:
        tx.stdin.write(os.fsencode(f'start\nupdate {branch} {original} {target}\nprepare\n'))
        tx.stdin.flush()
        if tx.stdout.readline() != b'start: ok\n' or tx.stdout.readline() != b'prepare: ok\n':
            raise ValueError('cannot lock branch')
        if (repo('symbolic-ref', '-q', 'HEAD').rstrip(b'\n') != os.fsencode(branch)
                or repo('rev-parse', '--verify', 'HEAD').strip() != target.encode()
                or repo('status', '--porcelain', '--untracked-files=no')):
            raise ValueError('checkout changed')
        repo('read-tree', '-u', '-m', target, original)
        answer, _ = tx.communicate(b'commit\n')
        if tx.returncode or answer != b'commit: ok\n':
            raise ValueError('restore incomplete')


if __name__ == '__main__':
    try:
        if sys.argv[1:2] == ['--restore-branch']:
            restore_branch(*sys.argv[2:])
        else:
            preview(*sys.argv[1:])
    except (OSError, ValueError, SyntaxError, AttributeError, plistlib.InvalidFileException, subprocess.SubprocessError):
        sys.exit(2)
