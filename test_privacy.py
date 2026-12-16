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
                        GIT_AUTHOR_EMAIL='example@users.noreply.github.com',
                        GIT_COMMITTER_EMAIL='example@users.noreply.github.com',
                        PRIVACY_DENY_FILE=str(self.root / 'deny'))
        (self.root / 'tools').mkdir()
        shutil.copy(Path(__file__).parent / 'tools/privacy-check.sh', self.root / 'tools')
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

    def test_full_name_with_noreply_is_not_an_alias(self):
        self.env['GIT_AUTHOR_NAME'] = 'Example Contributor'
        self.git('commit', '-qm', 'example')
        self.scan(1)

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


if __name__ == '__main__':
    unittest.main()
