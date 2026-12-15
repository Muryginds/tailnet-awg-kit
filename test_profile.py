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
    def test_ipv6_control_and_log_are_excluded(self):
        self.assertEqual(self.setup_profile('::/0'), 0)
        nets = [ip.ip_network(n.strip()) for n in self.out.read_text().split('AllowedIPs = ')[1].split(',')]
        for addr in ('2606:b740:49::1', '2606:b740:1::1'):
            self.assertFalse(any(ip.ip_address(addr) in net for net in nets))
        self.assertTrue(any(ip.ip_address('2606:b740:2::1') in net for net in nets))

    def test_full_tunnel(self):
        self.assertEqual(self.setup_profile('0.0.0.0/0, ::/0'), 0)
        text=self.out.read_text(); self.assertIn('Jc = 4',text)
        nets=[ip.ip_network(n.strip()) for n in text.split('AllowedIPs = ')[1].strip().split(',')]
        from profile import EXCLUDES
        for version in (4, 6):
            same=[n for n in nets if n.version==version]
            excluded=[e for e in EXCLUDES if e.version==version]
            for ex in excluded:
                self.assertTrue(all(not n.overlaps(ex) for n in same), ex)
            self.assertEqual(sum(n.num_addresses for n in same)+sum(e.num_addresses for e in excluded), 2**same[0].max_prefixlen)
            self.assertFalse(any(a.overlaps(b) for i, a in enumerate(same) for b in same[i+1:]))
        self.assertEqual(os.stat(self.out).st_mode & 0o777, 0o600)
        self.assertNotEqual(self.setup_profile('192.0.2.0/24'), 0)
        self.assertEqual(self.out.read_text(),text)
    def test_control_plane_ranges_only_are_refused(self):
        for routes in ('192.200.0.0/24', '199.165.136.0/24', '192.200.0.0/24, 199.165.136.0/24'):
            with self.subTest(routes=routes):
                self.out.unlink(missing_ok=True)
                self.assertNotEqual(self.setup_profile(routes), 0); self.assertFalse(self.out.exists())
    def test_control_plane_range_next_to_tunnel(self):
        self.assertEqual(self.setup_profile('192.200.0.0/23'), 0)
        nets=[ip.ip_network(n.strip()) for n in self.out.read_text().split('AllowedIPs = ')[1].strip().split(',')]
        self.assertEqual(nets, [ip.ip_network('192.200.1.0/24')])
    def test_already_split(self):
        self.assertEqual(self.setup_profile('192.0.2.0/24'),0); self.assertEqual(self.out.read_text(),self.src.read_text())
    def test_empty_peer(self):
        self.assertNotEqual(self.setup_profile('100.64.0.0/10'),0); self.assertFalse(self.out.exists())

if __name__=='__main__': unittest.main()
