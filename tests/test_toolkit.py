import importlib.util
import json
import os
import sys
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


def module(name, path):
    spec=importlib.util.spec_from_file_location(name,path)
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result)
    return result


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.m=module('installer',ROOT/'scripts/install.py')
        self.tmp=tempfile.TemporaryDirectory(prefix='efficiency test ')
        self.addCleanup(self.tmp.cleanup);self.home=Path(self.tmp.name)

    def test_dry_run_writes_nothing(self):
        before=list(self.home.iterdir())
        self.m.install(self.home,['claude','codex'],True,True)
        self.assertEqual(before,list(self.home.iterdir()))

    def test_idempotent_hook_preserves_settings_and_launcher_handles_spaces(self):
        p=self.home/'.claude/settings.json';p.parent.mkdir()
        old={'model':'chosen-by-user','permissions':{'deny':['example']},
             'hooks':{'PostToolUse':[{'matcher':'Edit','hooks':[{'type':'command','command':'other-hook'}]}]}}
        p.write_text(json.dumps(old))
        for _ in range(2):
            self.m.install(self.home,['claude','codex'],True)
        d=json.loads(p.read_text())
        self.assertEqual(d['model'],old['model']);self.assertEqual(d['permissions'],old['permissions'])
        self.assertEqual(len(d['hooks']['PostToolUse']),2)
        self.assertEqual(d['hooks']['PostToolUse'][0],old['hooks']['PostToolUse'][0])
        result=subprocess.run([str(self.home/'.local/bin/codeburn-review'),'--help'],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.m.install(self.home,['claude','codex'],remove=True)
        self.assertEqual(json.loads(p.read_text()),old)
        self.assertFalse((self.home/'.claude/skills/codeburn-review').exists())

    def test_antigravity_gets_a_marked_copy_and_removal_is_scoped(self):
        # Antigravity does not document symlinked skills, so it gets a real copy.
        self.m.install(self.home,['claude','antigravity'])
        p=self.home/'.gemini/config/skills/codeburn-review'
        self.assertFalse(p.is_symlink());self.assertTrue((p/'SKILL.md').is_file())
        self.assertTrue((p/self.m.MARKER).exists())
        self.m.install(self.home,['claude','antigravity'])  # idempotent
        self.m.install(self.home,['antigravity'],remove=True)
        self.assertFalse(p.exists())
        self.assertTrue((self.home/'.claude/skills/codeburn-review').is_symlink())
        self.assertTrue((self.home/'.local/bin/codeburn-review').exists())

    def test_unmanaged_antigravity_skill_is_preserved(self):
        p=self.home/'.gemini/config/skills/codeburn-review';p.mkdir(parents=True)
        (p/'mine').write_text('keep')
        with self.assertRaises(ValueError):self.m.install(self.home,['antigravity'])
        with self.assertRaises(ValueError):self.m.install(self.home,['antigravity'],remove=True)
        self.assertEqual((p/'mine').read_text(),'keep')

    def test_installed_check_action_and_passive_hook_coexist(self):
        self.m.install(self.home, ['claude', 'codex'], claude_hook=True)
        sid = '01234567-89ab-4cde-8fab-0123456789ab'
        cli = self.home/'.local/bin/codeburn-review'
        codeburn = cli.with_name('codeburn')
        row = dict(provider='codex', sessionId=sid, calls=3, inputTokens=7,
                   cacheReadTokens=12, cacheWriteTokens=0, outputTokens=4)
        codeburn.write_text("#!/bin/sh\necho '" + json.dumps([row]) + "'\n")
        codeburn.chmod(0o700)
        env = dict(os.environ, HOME=str(self.home), XDG_STATE_HOME=str(self.home/'state'),
                   CODEX_THREAD_ID=sid, PATH=str(cli.parent)+os.pathsep+os.environ['PATH'])
        transcript = self.home/'rollout.jsonl'
        transcript.write_text(json.dumps(dict(type='session_meta', payload=dict(id=sid)))+'\n')
        def invoke(*args):
            proc = subprocess.run([cli, *args], input='{}', text=True, env=env, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return proc.stdout
        receipt = json.loads(invoke('check', '--transcript', str(transcript), '--json'))
        self.assertEqual(receipt['native']['calls'], 3)
        self.assertEqual(receipt['native']['cacheReadTokens'], 12)
        invoke('action', 'batch')
        decision = self.home/'state/codeburn-review/actions'/('codex-'+sid+'.json')
        self.assertEqual(json.loads(decision.read_text()), dict(checked=receipt['checked'], action='batch'))
        self.assertEqual(invoke('hook', '--provider', 'claude'), '')
        service = self.home/'.agents/skills/codeburn-review/systemd/codeburn-review.service'
        self.assertIn('%h/.local/share/token-efficiency-setup/skills/codeburn-review/scripts/periodic.py',
                      service.read_text())

    def test_conflicting_skill_is_preserved(self):
        p=self.home/'.claude/skills/codeburn-review';p.mkdir(parents=True)
        (p/'mine').write_text('keep')
        with self.assertRaises(ValueError):self.m.install(self.home,['claude'])
        self.assertEqual((p/'mine').read_text(),'keep')


class PublicContentTests(unittest.TestCase):
    def test_secret_and_path_patterns_do_not_print_values(self):
        m=module('privacy',ROOT/'scripts/check_public_content.py')
        self.assertIn('API key shape',m.inspect(Path('example.txt'),'sk-'+'A'*40))
        self.assertIn('personal absolute path',m.inspect(Path('example.txt'),'/home/'+'private-user/work'))
        self.assertEqual(m.inspect(Path('example.md'),'Use ~/.config or /path/to/worktree.'),[])


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.m=module('evidence',ROOT/'scripts/check_evidence.py')
        self.data=json.loads((ROOT/'data/anonymized-observations.json').read_text())

    def test_only_anonymous_aggregates_and_reproducible_arithmetic(self):
        changes=self.m.validate(self.data)
        self.assertEqual(changes, {'responses':9.9,'new_input_and_writes':-4.9,
                                  'cached_input':-35.6,'output':35.7})
        self.assertFalse(self.data['workloads_matched'])
        self.assertFalse(self.data['accepted_work_comparison_available'])

    def test_identifying_fields_and_free_text_are_rejected(self):
        self.data['usage']['before']['project_name']='example'
        with self.assertRaises(ValueError):self.m.validate(self.data)
        del self.data['usage']['before']['project_name']
        self.data['lead_contexts'][0]['sample']='identifying-label'
        with self.assertRaises(ValueError):self.m.validate(self.data)


def load_tests(loader, tests, pattern):
    scripts = ROOT/'skills/codeburn-review/scripts'
    sys.path.insert(0, str(scripts))
    for path in sorted(scripts.glob('test_*.py')):
        tests.addTests(loader.loadTestsFromModule(module('skill_'+path.stem, path)))
    return tests
