import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest

SOURCE = Path(__file__).resolve().parents[1]

class PayloadInstallationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.package = self.root / 'package'
        shutil.copytree(SOURCE, self.package, ignore=shutil.ignore_patterns('.git', '__pycache__', '.DS_Store'))
        (self.package / 'gstack_runtime.py').write_text("from pathlib import Path\ndef install(home, hosts): return home / 'fake-gstack'\ndef ensure_browser(home): pass\n")
        self.home = self.root / 'profile'
        self.home.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / '.config'), PYTHONDONTWRITEBYTECODE='1')
        self.env.pop('CODEX_HOME', None)
        self.inventory = json.loads((self.package / 'payload/payload-manifest.json').read_text())

    def run_install(self, *hosts):
        args = [sys.executable, str(self.package / 'install.py'), '--home', str(self.home)]
        for host in hosts:
            args += ['--host', host]
        return subprocess.run(args, env=self.env, cwd=self.root, capture_output=True, text=True, timeout=30)

    def test_host_discovery_files_and_repeat_install(self):
        result = self.run_install('codex', 'opencode', 'antigravity')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        roots = [self.home / '.agents/skills', self.home / '.config/opencode/skills', self.home / '.gemini/config/skills']
        for item in self.inventory['skills']:
            source = self.package / 'payload/skills' / item['id']
            for relative in (p.relative_to(source) for p in source.rglob('*') if p.is_file()):
                for root in roots:
                    self.assertEqual((root / item['id'] / relative).read_bytes(), (source / relative).read_bytes())
        for item in self.inventory['agents']:
            name = item['id'] + '.md'
            source = self.package / 'payload/agents' / name
            if not source.exists():
                source = self.package / 'payload/egm-upstream/agents' / name
            for root in (self.home / '.config/opencode/agents', self.home / '.gemini/config/agents'):
                installed = (root / name).read_text()
                self.assertIn(source.read_text(), installed)
                if item['id'].startswith('egm-'):
                    self.assertIn(str(self.home / '.local/share/bflow-framework/egm-upstream/upstream'), installed)
            config = tomllib.loads((self.home / '.codex/config.toml').read_text())
            role = config['agents'][item['id']]
            role_path = self.home / '.codex' / role['config_file']
            role_data = tomllib.loads(role_path.read_text())
            self.assertIn(source.read_text(), role_data['developer_instructions'])
            if item['id'].startswith('egm-'):
                self.assertIn(str(self.home / '.local/share/bflow-framework/egm-upstream/upstream'), role_data['developer_instructions'])
        egm = self.home / '.local/share/bflow-framework/egm-upstream'
        for relative in ('LICENSE', 'upstream/agents/synthesizer.md', 'upstream/resources/document_standards/zoom-out-standard.md'):
            self.assertTrue((egm / relative).is_file(), relative)
        result = self.run_install('codex', 'opencode', 'antigravity')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_selected_host_does_not_install_other_host_agents(self):
        result = self.run_install('opencode')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertTrue((self.home / '.config/opencode/agents/egm-design.md').is_file())
        self.assertFalse((self.home / '.gemini/config').exists())
        self.assertFalse((self.home / '.codex').exists())

    def test_conflict_is_preserved_without_partial_install(self):
        path = self.home / '.agents/skills/grill-me/SKILL.md'
        path.parent.mkdir(parents=True)
        path.write_text('local customized skill')
        result = self.run_install('codex')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(path.read_text(), 'local customized skill')
        self.assertFalse((self.home / '.local/share/bflow-framework/runtime/bflow_hook.py').exists())

    def test_opencode_agent_metadata_preserves_restrictions(self):
        result = self.run_install('opencode')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        path = self.home / '.config/opencode/agents/planner.md'
        text = path.read_text()
        frontmatter = text.split('---', 2)[1]
        self.assertIn('mode: "subagent"', frontmatter)
        permissions = json.loads(next(line[len('permissions: '):] for line in frontmatter.splitlines() if line.startswith('permissions: ')))
        self.assertEqual(permissions[0], {'action': '*', 'resource': '*', 'effect': 'deny'})
        allowed = {entry['action'] for entry in permissions if entry['effect'] == 'allow'}
        self.assertEqual(allowed, {'read', 'grep', 'glob'})
        self.assertIn((self.package / 'payload/agents/planner.md').read_text(), text)

    def test_missing_egm_agent_fails_before_changes(self):
        (self.package / 'payload/egm-upstream/agents/egm-design.md').unlink()
        result = self.run_install('opencode')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('egm-design', result.stderr)
        self.assertFalse((self.home / '.local/share/bflow-framework').exists())

if __name__ == '__main__':
    unittest.main()
