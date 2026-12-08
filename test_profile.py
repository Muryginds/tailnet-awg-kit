import ipaddress as ip
import os, subprocess, tempfile, unittest
from pathlib import Path

KIT = Path(__file__).with_name('kit.sh')
class ProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name)/'original.conf'; self.out = self.src.with_name('split.conf')
    def setup_profile(self, routes):
        text = '[Interface]\nJc = 4\n[Peer]\nAllowedIPs = ' + routes + '\n'
        self.src.write_text(text)
        r = subprocess.run(['sh', KIT, 'setup', self.src, self.out], capture_output=True)
        self.assertEqual(self.src.read_text(), text)
        return r.returncode
    def test_full_tunnel(self):
        self.assertEqual(self.setup_profile('0.0.0.0/0, ::/0'), 0)
        text=self.out.read_text(); self.assertIn('Jc = 4',text)
        nets=[ip.ip_network(n.strip()) for n in text.split('AllowedIPs = ')[1].strip().split(',')]
        for version, exclude in [(4,'100.64.0.0/10'),(6,'fd7a:115c:a1e0::/48')]:
            same=[n for n in nets if n.version==version]; ex=ip.ip_network(exclude)
            self.assertTrue(all(not n.overlaps(ex) for n in same))
            self.assertEqual(sum(n.num_addresses for n in same)+ex.num_addresses,2**ex.max_prefixlen)
        self.assertEqual(os.stat(self.out).st_mode & 0o777, 0o600)
        self.assertNotEqual(self.setup_profile('192.0.2.0/24'), 0)
        self.assertEqual(self.out.read_text(),text)
    def test_already_split(self):
        self.assertEqual(self.setup_profile('192.0.2.0/24'),0); self.assertEqual(self.out.read_text(),self.src.read_text())
    def test_empty_peer(self):
        self.assertNotEqual(self.setup_profile('100.64.0.0/10'),0); self.assertFalse(self.out.exists())

if __name__=='__main__': unittest.main()
