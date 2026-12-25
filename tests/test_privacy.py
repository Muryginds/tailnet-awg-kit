"""Exercise the privacy gate offline in a disposable repository, never in the caller's Git index."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class Privacy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(HOME=str(self.root), GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_AUTHOR_NAME='example', GIT_COMMITTER_NAME='example',
                        GIT_AUTHOR_EMAIL='example' + '@users.noreply.github.com',
                        GIT_COMMITTER_EMAIL='example' + '@users.noreply.github.com',
                        PRIVACY_DENY_FILE=str(self.root / 'deny'))
        (self.root / 'tools').mkdir()
        shutil.copy(Path(__file__).resolve().parent.parent / 'tools/privacy-check.sh', self.root / 'tools')
        self.git('init', '-q')
        self.git('add', 'tools/privacy-check.sh')
        (self.root / 'deny').write_text('hidden-alias\n')

    def git(self, *args):
        subprocess.run(['git', *args], cwd=self.root, env=self.env, check=True, capture_output=True)

    def scan(self, rc):
        result = subprocess.run(['sh', 'tools/privacy-check.sh'], cwd=self.root, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=10)
        self.assertEqual(result.returncode, rc)
        self.assertNotIn('hidden-alias', result.stdout)
        self.assertNotIn('synthetic-value', result.stdout)
        return result.stdout

    def test_denied_committer_not_visible_in_patch(self):
        self.env['GIT_COMMITTER_NAME'] = 'hidden-alias'
        self.git('commit', '-qm', 'example')
        self.scan(1)

    def test_email_as_committer_name_with_noreply_is_redacted(self):
        self.env['GIT_COMMITTER_NAME'] = 'synthetic-value' + '@gmail.com'
        self.git('commit', '-qm', 'example')
        self.scan(1)

    def test_at_in_author_alias_outside_generic_domains(self):
        self.env['GIT_AUTHOR_NAME'] = 'synthetic-value' + '@example.org'
        self.git('commit', '-qm', 'example')
        self.scan(1)

    def test_generic_pattern_in_committer_metadata(self):
        self.env['GIT_COMMITTER_NAME'] = 'Private' + 'Key-synthetic-value'
        self.git('commit', '-qm', 'example')
        self.scan(1)

    def test_display_name_with_noreply_address_is_accepted(self):
        # GitHub writes merge commits with the profile display name; only the
        # address must be noreply. Names themselves are the deny-list's business.
        self.env['GIT_AUTHOR_NAME'] = 'Example Contributor'
        self.git('commit', '-qm', 'example')
        self.scan(0)

    def test_github_merge_committer_is_accepted(self):
        self.env['GIT_COMMITTER_NAME'] = 'GitHub'
        self.env['GIT_COMMITTER_EMAIL'] = 'noreply' + '@github.com'
        self.git('commit', '-qm', 'example', '--allow-empty')
        self.scan(0)

    def test_tracked_spaces_and_deleted_secret_are_redacted(self):
        name = 'fixture with spaces'
        (self.root / name).write_text('Private' + 'Key = synthetic-value\n')
        self.git('add', name)
        self.git('commit', '-qm', 'fixture')
        self.assertIn('[FAIL] tracked', self.scan(1))
        self.git('rm', '-q', name)
        self.git('commit', '-qm', 'delete fixture')
        self.scan(1)

    def test_clean_and_invalid_pattern_have_different_results(self):
        (self.root / 'sample').write_text('ok\n')
        self.git('add', 'sample')
        self.git('commit', '-qm', 'example')
        self.scan(0)
        (self.root / 'deny').write_text('[\n')
        self.scan(2)


    # --- hardening after the v1.1.0 review ---

    def test_pem_blocks_and_tokens_are_caught(self):
        (self.root / 'notes.txt').write_text(
            '-----BEGIN ' + 'PRIVATE KEY-----\nPrivate' + ' Key = synthetic-value\n'
            'token AK' + 'IAABCDEFGHIJKLMNOP and gh' + 'p_' + 'A' * 36 + '\nmail x@proton' + '.me\n')
        self.git('add', 'notes.txt')
        self.git('commit', '-qm', 'fixture')
        out = self.scan(1)
        self.assertIn('[FAIL] tracked', out)
        self.assertNotIn('AKIA', out)

    def merge_with_resolution(self, branch, content):
        r = subprocess.run(['git', 'merge', '-q', branch], cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)  # a real conflict
        (self.root / 'f').write_text(content)
        self.git('add', 'f')
        self.git('commit', '-qm', 'merge ' + branch)

    def test_secret_that_exists_only_in_merge_resolutions_is_scanned(self):
        # `git log -p` prints no patch for merges: without --cc the secret never reaches the scan.
        base = subprocess.run(['git', 'symbolic-ref', '--short', 'HEAD'], cwd=self.root, env=self.env,
                              capture_output=True, text=True).stdout.strip()
        (self.root / 'f').write_text('line\n')
        self.git('add', 'f')
        self.git('commit', '-qm', 'base')
        self.git('checkout', '-qb', 'side')
        (self.root / 'f').write_text('side\n')
        self.git('commit', '-qam', 'side')
        self.git('checkout', '-q', base)
        (self.root / 'f').write_text('main\n')
        self.git('commit', '-qam', 'main')
        self.git('branch', 'clean')
        self.merge_with_resolution('side', 'main\nside\nPrivate' + 'Key = synthetic-value\n')
        self.git('checkout', '-q', 'clean')
        (self.root / 'f').write_text('other\n')
        self.git('commit', '-qam', 'other')
        self.git('checkout', '-q', base)
        self.merge_with_resolution('clean', 'main\nside\n')  # the tree is clean again
        self.assertNotIn('synthetic-value', (self.root / 'f').read_text())
        plain = subprocess.run(['git', 'log', '--all', '-p'], cwd=self.root, env=self.env, capture_output=True, text=True).stdout
        self.assertNotIn('synthetic-value', plain)  # proves the gap this test closes
        self.scan(1)

    def test_binary_file_secret_in_history_is_scanned(self):
        # a NUL byte makes git print "Binary files differ" unless --text is used
        (self.root / 'blob.bin').write_bytes(b'ok\x00hidden-alias\n')
        self.git('add', 'blob.bin')
        self.git('commit', '-qm', 'fixture')
        self.git('rm', '-q', 'blob.bin')
        self.git('commit', '-qm', 'delete fixture')
        self.scan(1)

    def test_shallow_clone_is_refused(self):
        self.git('commit', '-qm', 'example')
        clone = self.root / 'clone'
        subprocess.run(['git', 'clone', '-q', '--depth', '1', 'file://' + str(self.root), str(clone)],
                       env=self.env, check=True, capture_output=True)
        result = subprocess.run(['sh', 'tools/privacy-check.sh'], cwd=clone, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertIn('shallow', result.stdout)

    def test_deny_list_term_inside_the_checker_is_caught(self):
        with open(self.root / 'tools/privacy-check.sh', 'a') as f:
            f.write('# hidden-alias\n')
        self.git('commit', '-qam', 'edit checker')
        self.scan(1)

    def test_deny_file_that_is_a_directory_is_an_error(self):
        (self.root / 'denydir').mkdir()
        self.env['PRIVACY_DENY_FILE'] = str(self.root / 'denydir')
        self.scan(2)

    def test_non_git_checkout_is_an_error(self):
        elsewhere = Path(tempfile.mkdtemp())  # outside the fixture repository on purpose
        self.addCleanup(shutil.rmtree, elsewhere, ignore_errors=True)
        (elsewhere / 'tools').mkdir(parents=True)
        shutil.copy(self.root / 'tools/privacy-check.sh', elsewhere / 'tools')
        result = subprocess.run(['sh', 'tools/privacy-check.sh'], cwd=elsewhere, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=10)
        self.assertEqual(result.returncode, 2)


if __name__ == '__main__':
    unittest.main()
