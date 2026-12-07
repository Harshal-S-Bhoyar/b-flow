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
        if args[:2] == ['git', 'init']:
            Path(args[2]).mkdir(parents=True)
        if args[:2] == ['git', 'rev-parse']:
            return subprocess.CompletedProcess(args, 0, gstack.REVISION + '\n', '')
        if args[:2] == ['bash', 'setup']:
            checkout = Path(kwargs['cwd'])
            for name in ('bin/gstack-skill-start', 'bin/gstack-skill-end', 'browse/dist/browse'):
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
            if args[:2] == ['bash', 'setup']:
                raise subprocess.CalledProcessError(1, args)
            return self.fake_command(args, **kwargs)
        with mock.patch.object(gstack.shutil, 'which', return_value='/bin/example'), mock.patch.object(gstack.subprocess, 'run', side_effect=fail):
            with self.assertRaises(subprocess.CalledProcessError):
                gstack.install(self.home, ['codex'])
        self.assertFalse((self.home / '.claude/skills/gstack').exists())

    def test_browser_rejects_symlinked_ancestor(self):
        outside = Path(self.temp.name) / 'outside'
        outside.mkdir()
        (self.home / '.claude').symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            gstack.ensure_browser(self.home)

if __name__ == '__main__':
    unittest.main()
