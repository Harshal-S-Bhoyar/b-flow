import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location('gstack_runtime', Path(__file__).resolve().parents[1] / 'gstack_runtime.py')
gstack = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gstack)

class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'home'
        self.home.mkdir()

    def fake_command(self, args, **kwargs):
        if len(args) >= 2 and args[1] == '--version':
            return subprocess.CompletedProcess(args, 0, '1.4.2\n', '')
        if len(args) >= 2 and args[1] == 'init':
            Path(args[2]).mkdir(parents=True)
        if len(args) >= 2 and args[1] == 'rev-parse':
            return subprocess.CompletedProcess(args, 0, gstack.REVISION + '\n', '')
        if len(args) >= 2 and args[1] == 'setup':
            checkout = Path(kwargs['cwd'])
            for name in (*gstack.REQUIRED_HELPERS, 'browse/dist/browse'):
                path = checkout / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('#!/bin/sh\nexit 0\n')
        return subprocess.CompletedProcess(args, 0, '', '')

    def test_install_and_repeat_do_not_mutate_profiles(self):
        with mock.patch.object(gstack.shutil, 'which', return_value='/bin/example'), mock.patch.object(gstack.subprocess, 'run', side_effect=self.fake_command) as runner:
            target = gstack.install(self.home, ['codex'])
            self.assertTrue((target / 'bin/gstack-skill-start').exists())
            count = runner.call_count
            self.assertEqual(gstack.install(self.home, ['codex']), target)
            self.assertEqual(runner.call_count, count)
            self.assertFalse((self.home / '.codex').exists())

    def test_existing_runtime_is_preserved(self):
        target = self.home / '.claude/skills/gstack'
        target.mkdir(parents=True)
        (target / 'user-file').write_text('preserve')
        with self.assertRaisesRegex(ValueError, 'preserved'):
            gstack.install(self.home, ['codex'])
        self.assertEqual((target / 'user-file').read_text(), 'preserve')

    def test_failed_setup_leaves_no_runtime(self):
        def fail(args, **kwargs):
            if len(args) >= 2 and args[1] == 'setup':
                raise subprocess.CalledProcessError(1, args)
            return self.fake_command(args, **kwargs)
        with mock.patch.object(gstack.shutil, 'which', return_value='/bin/example'), mock.patch.object(gstack.subprocess, 'run', side_effect=fail):
            with self.assertRaises(subprocess.CalledProcessError):
                gstack.install(self.home, ['codex'])
        self.assertFalse((self.home / '.claude/skills/gstack').exists())

    def test_dynamic_tool_discovery_without_path(self):
        fake_home = self.home
        bun_name = 'bun.exe' if gstack.os.name == 'nt' else 'bun'
        bun_path = fake_home / '.bun' / 'bin' / bun_name
        bun_path.parent.mkdir(parents=True)
        bun_path.write_text('fake', encoding='utf-8')
        with mock.patch.object(gstack.shutil, 'which', return_value=None), \
                mock.patch.object(gstack.Path, 'home', return_value=fake_home):
            self.assertEqual(gstack._find_bun(), str(bun_path))
        if gstack.os.name == 'nt':
            git_dir = self.home / 'PortableGit'
            (git_dir / 'cmd').mkdir(parents=True)
            (git_dir / 'bin').mkdir(parents=True)
            fake_git = git_dir / 'cmd' / 'git.exe'
            fake_bash = git_dir / 'bin' / 'bash.exe'
            fake_git.write_text('fake', encoding='utf-8')
            fake_bash.write_text('fake', encoding='utf-8')
            with mock.patch.object(gstack.shutil, 'which', side_effect=lambda name: str(fake_git) if name == 'git' else None):
                self.assertEqual(Path(gstack._find_bash()).resolve(), fake_bash.resolve())

    def test_browser_rejects_symlinked_ancestor(self):
        outside = Path(self.temp.name) / 'outside'
        outside.mkdir()
        try:
            (self.home / '.claude').symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, 'winerror', None) == 1314:
                self.skipTest('Windows Developer Mode / symlink privilege required')
            raise
        with self.assertRaisesRegex(ValueError, 'symlink'):
            gstack.ensure_browser(self.home)

if __name__ == '__main__':
    unittest.main()
