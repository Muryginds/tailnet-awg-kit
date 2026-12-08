"""Exercise the installer in a temporary filesystem with simulated launchd."""
import os, subprocess, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent
OLD = 'local.tailscale-awg-bypass'
NEW = 'local.tailnet-kit.relays'
class Migration(unittest.TestCase):
    def run_case(self, reply, broken=False, tty=True, active=True):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup); d=Path(temp.name)
        for p in ('bin','Library/LaunchDaemons','Library/PrivilegedHelperTools','var/run','var/db','var/log'): (d/p).mkdir(parents=True)
        script=(ROOT/'relay/manage.sh').read_text().replace('PATH=/usr/bin:',f'PATH={d}/bin:/usr/bin:')
        for p in ('/Library/','/var/run/','/var/db/','/var/log/'): script=script.replace(p,str(d)+p)
        for p in ('/usr/bin/python3','/usr/libexec/PlistBuddy'): script=script.replace(p,str(d/'bin'/Path(p).name))
        script=script.replace('[ -t 0 ]','true' if tty else 'false') # opt into simulated interactive input
        (d/'manage.sh').write_text(script)
        for f in ('job.plist','sync.py'): (d/f).write_bytes((ROOT/'relay'/f).read_bytes())
        cmds={'uname':'printf Darwin','id':'printf 0','install':'shift 6; cp "$1" "$2"','PlistBuddy':f'case "$2" in "Print :Label") printf {OLD};; esac; exit 0','python3':'printf "%s\\n" "$*" >> calls; exit 0','launchctl':'''case "$1" in print) test -f "${2#system/}.active";; bootout) rm "${2#system/}.active";; bootstrap) label=$(basename "$3" .plist); [ "$label:$BROKEN" != "local.tailnet-kit.relays:True" ] && touch "$label.active";; esac'''}
        for name,body in cmds.items(): path=d/'bin'/name; path.write_text('#!/bin/sh\n'+body+'\n'); path.chmod(0o755)
        old=d/'Library/LaunchDaemons'/(OLD+'.plist'); old.write_text('fixture')
        if active: (d/(OLD+'.active')).touch()
        if broken=='log': script=script.replace('  msg=', '  case "$*" in stopped*|rollback*) return 1;; esac\n  msg='); (d/'manage.sh').write_text(script)
        r=subprocess.run(['sh','manage.sh','install'],cwd=d,input=reply+'\n',text=True,capture_output=True,env={**os.environ,'BROKEN':str(broken)})
        return d,old,r
    def test_log_failure(self):
        d,old,r=self.run_case('yes','log'); self.assertNotEqual(r.returncode,0); self.assertTrue((d/(OLD+'.active')).exists()); self.assertTrue(old.exists()); self.assertFalse(any((d/'var/run').iterdir()))
    def test_no_terminal(self):
        d,old,r=self.run_case('yes',tty=False); self.assertNotEqual(r.returncode,0); self.assertTrue(old.exists()); self.assertTrue((d/(OLD+'.active')).exists())
    def test_unloaded(self):
        d,old,r=self.run_case('yes',True,active=False); self.assertTrue(old.exists()); self.assertFalse((d/(OLD+'.active')).exists()); self.assertFalse((d/'Library/LaunchDaemons'/(NEW+'.plist')).exists()); self.assertFalse(any((d/'Library/PrivilegedHelperTools').iterdir())); self.assertFalse(any((d/'var/run').iterdir()))
    def test_failed_install_cleans_owned_routes(self):
        d,old,r=self.run_case('yes',True)
        self.assertNotEqual(r.returncode,0); self.assertIn('--cleanup-owned',(d/'calls').read_text())
    def test_confirm(self):
        d,old,r=self.run_case('yes'); self.assertEqual(r.returncode,0,r.stderr); self.assertFalse(old.exists()); self.assertTrue((d/(NEW+'.active')).exists()); self.assertTrue(list((d/'var/db').rglob(OLD+'.plist')))
    def test_decline(self):
        d,old,r=self.run_case(''); self.assertTrue(old.exists()); self.assertTrue((d/(OLD+'.active')).exists()); self.assertFalse((d/(NEW+'.active')).exists())
    def test_rollback(self):
        d,old,r=self.run_case('yes',True); self.assertNotEqual(r.returncode,0); self.assertTrue(old.exists()); self.assertTrue((d/(OLD+'.active')).exists()); self.assertFalse((d/(NEW+'.active')).exists()); self.assertIn('rollback',next((d/'var/log').glob('*.log')).read_text())
if __name__=='__main__': unittest.main()
