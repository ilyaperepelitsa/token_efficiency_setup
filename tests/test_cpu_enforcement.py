import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'cpu/cpu_enforcement.py'
sys.path.insert(0, str(SOURCE.parent))


class Enforcement(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('cpu_enforcement', SOURCE)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.table = self.root / 'CPU.md'
        self.table.write_text('Logical CPUs: 6\nSystem reserve: 4\nProject CPU limit: 5\n'
            '| Project | Count | Reserved | Active | Borrowed |\n| --- | --- | --- | --- | --- |\n'
            '| alpha | 2 | 0,1 | true | - |\n| beta | 2 | 2,3 | false | - |\n')
        self.config = self.root / 'config.json'
        self.config.write_text(json.dumps({'file': str(self.table), 'runtime': str(self.root/'state'),
            'projects': {'alpha': {'roots': [str(self.root/'alpha')], 'unit_prefixes': ['alpha-']},
                         'beta': {'roots': [str(self.root/'beta')], 'unit_prefixes': ['beta-']}}}))
        self.cfg = self.m.load_config(self.config)

    def test_service_inventory_retries_once_after_a_timeout(self):
        argv = ['systemctl', '--user', 'list-units', '--output=json']
        with patch.object(subprocess, 'check_output',
                          side_effect=[subprocess.TimeoutExpired(argv, 5), '[]']) as query:
            self.assertEqual(self.m.control(*argv[2:]), '[]')
        self.assertEqual(query.call_count, 2)
        self.assertEqual(sum(call.kwargs['timeout'] for call in query.call_args_list), 10)
        self.assertTrue(all(call.args == (argv,) for call in query.call_args_list))

    def test_persistent_timeout_fails_closed_and_mutations_are_not_retried(self):
        for verb, expected_calls in [('list-units', 2), ('set-property', 1)]:
            with self.subTest(verb=verb):
                with patch.object(subprocess, 'check_output',
                                  side_effect=subprocess.TimeoutExpired(verb, 5)) as query:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        self.m.control(verb)
                self.assertEqual(query.call_count, expected_calls)

    def test_systemd_optional_workdir_is_independent_of_sampler_cwd(self):
        worktree = self.root/'alpha'
        worktree.mkdir(exist_ok=True)
        with unittest.mock.patch('os.getcwd',return_value=str(worktree)):
            self.assertIsNone(self.m.identify(self.cfg,'desktop.service',{'WorkingDirectory':'!'+str(self.root)}))
            self.assertIsNone(self.m.identify(self.cfg,'desktop.service',{'WorkingDirectory':'relative'}))
            self.assertEqual(self.m.identify(self.cfg,'runner.service',{'WorkingDirectory':'!'+str(self.root/'beta')}),'beta')

    def test_prefix_and_worktree_identification(self):
        self.assertEqual(self.m.identify(self.cfg, 'alpha-compile.service', {}), 'alpha')
        self.assertEqual(self.m.identify(self.cfg, 'random.service',
            {'WorkingDirectory': str(self.root/'beta/build')}), 'beta')
        self.assertIsNone(self.m.identify(self.cfg, 'other.service',
            {'WorkingDirectory': str(self.root/'alphabet')}))

    def test_admission_rejects_inactive_host_and_stale_masks(self):
        with self.assertRaises(ValueError): self.m.allowed(self.cfg, 'beta', {2,3}, set())
        with self.assertRaises(ValueError): self.m.allowed(self.cfg, 'alpha', set(range(6)), {4})
        with self.assertRaises(ValueError): self.m.allowed(self.cfg, 'alpha', set(range(6)), {0,2})
        self.assertEqual(self.m.allowed(self.cfg, 'alpha', {0,1,2}, {0}), {0})
        with self.assertRaises(ValueError): self.m.allowed(self.cfg, 'alpha', {2,3}, set())

    def test_reservation_change_is_read_again_not_cached(self):
        self.assertEqual(self.m.allowed(self.cfg, 'alpha', set(range(6)), set()), {0,1})
        self.table.write_text(self.table.read_text().replace('| alpha | 2 | 0,1', '| alpha | 1 | 1'))
        self.assertEqual(self.m.allowed(self.cfg, 'alpha', set(range(6)), set()), {1})
        with self.assertRaises(ValueError): self.m.allowed(self.cfg, 'alpha', set(range(6)), {0})

    def test_live_waiter_blocks_inactive_and_loan_release(self):
        holder = {'project': 'alpha', 'unit': 'alpha-waiter.service', 'cpus': [0], 'state': 'active'}
        with patch.object(self.m, 'holders', return_value=[holder]):
            with self.assertRaises(ValueError): self.m.assert_drained(self.cfg, 'alpha', {0})
            self.m.assert_drained(self.cfg, 'alpha', {1})

    def test_old_allocation_still_live_blocks_new_owner(self):
        holders = [{'project': 'beta', 'unit': 'beta-old.service', 'cpus': [0], 'state': 'active'}]
        with self.assertRaises(ValueError): self.m.no_conflicts('alpha', {0,1}, holders)
        self.m.no_conflicts('alpha', {1}, holders)

    def test_restart_rechecks_and_properties_only_narrow(self):
        info = {'EffectiveCPUs': '0-3', 'AllowedCPUs': '0', 'WorkingDirectory': str(self.root/'alpha')}
        with patch.object(self.m, 'unit_info', return_value=info), \
             patch.object(self.m, 'holders', return_value=[]), \
             patch.object(self.m, 'set_mask') as setter:
            result = self.m.admit(self.cfg, 'alpha-test.service')
            self.assertEqual(result, {0})
            setter.assert_called_once_with('alpha-test.service', {0})
            self.table.write_text(self.table.read_text().replace('| alpha | 2 | 0,1', '| alpha | 1 | 1'))
            with self.assertRaises(ValueError): self.m.admit(self.cfg, 'alpha-test.service')

    def test_hook_wraps_multiline_shell_without_changing_arguments(self):
        command = "python3 - <<'PY'\nprint('literal $HOME; `x`')\nPY"
        body = {'tool_name': 'Bash', 'hook_event_name': 'PreToolUse',
                'cwd': str(self.root/'alpha'), 'tool_input': {'command': command, 'timeout': 123}}
        result = self.m.pre_hook(self.cfg, body, 'claude')['hookSpecificOutput']
        self.assertNotIn('permissionDecision', result)
        self.assertEqual(result['updatedInput']['timeout'], 123)
        args = __import__('shlex').split(result['updatedInput']['command'])
        self.assertEqual(args[args.index('--command')+1], command)
        self.assertEqual(self.m.pre_hook(self.cfg, body, 'codex')['hookSpecificOutput']['permissionDecision'], 'allow')

    def test_compact_hook_keeps_real_command_visible_with_a_short_prefix(self):
        runner=self.root/'cpu-run';runner.write_text('#!/bin/sh\n')
        self.cfg['compact_commands']=True;self.cfg['compact_runner']=str(runner)
        command="sed -n '90,113p' plan/file.hpp"
        body={'tool_name':'Bash','cwd':str(self.root/'alpha'),'tool_input':{'command':command,'timeout':123}}
        with patch.object(self.m,'DEFAULT_CONFIG',self.config):
            result=self.m.pre_hook(self.cfg,body,'codex')['hookSpecificOutput']['updatedInput']
        args=__import__('shlex').split(result['command'])
        self.assertEqual(args[0],str(runner))
        self.assertRegex(args[1],r'^[0-9a-f]{12}$')
        self.assertEqual(args[2:],["--",command])
        self.assertEqual(result['timeout'],123)
        self.assertNotIn('--config',result['command'])
        self.assertNotIn('--project',result['command'])
        self.assertNotIn("'\"'\"'",result['command'])
        ticket=list((self.cfg['runtime']/'tickets').glob(args[1]+'*.json'))
        self.assertEqual(len(ticket),1)
        row=json.loads(ticket[0].read_text())
        self.assertEqual(row['cwd'],str(self.root/'alpha'))
        self.assertNotIn('command',row)

    def test_shell_quote_preserves_expansion_and_multiline_text(self):
        commands=["sed -n '1,4p' file",'printf "%s" "$HOME"',"cat <<'EOF'\n$HOME `literal` \\\nEOF",
                  "rg '!*.csv' .",'echo "$(printf unsafe)"',"printf '%s' 'a\\b'",'--help']
        for command in commands:
            for shell in [shell for shell in ['/bin/bash','/usr/bin/zsh'] if Path(shell).is_file()]:
                argv=[sys.executable,'-c','import json,sys; print(json.dumps(sys.argv[1]))']
                line=__import__('shlex').join(argv)+' '+self.m.quote_shell_command(command)
                p=subprocess.run([shell,'-lc',line],capture_output=True,text=True)
                self.assertEqual(p.returncode,0,p.stderr)
                self.assertEqual(json.loads(p.stdout),command)

    def test_compact_reference_rejects_missing_and_ambiguous_requests(self):
        folder=self.cfg['runtime']/'tickets';folder.mkdir(parents=True)
        first='a'*32;second='a'*12+'b'*20
        (folder/(first+'.json')).write_text('{}')
        self.assertEqual(self.m.resolve_ticket(self.cfg,first[:12]),first)
        (folder/(second+'.json')).write_text('{}')
        with self.assertRaises(ValueError):self.m.resolve_ticket(self.cfg,first[:12])
        with self.assertRaises(ValueError):self.m.resolve_ticket(self.cfg,'../bad')
        with self.assertRaises(ValueError):self.m.resolve_ticket(self.cfg,'f'*12)

    def test_hook_inactive_blocks_execution_but_allows_standalone_activation(self):
        body = {'tool_name': 'Bash', 'cwd': str(self.root/'beta'), 'tool_input': {'command': 'make -j2'}}
        self.assertEqual(self.m.pre_hook(self.cfg, body, 'claude')['hookSpecificOutput']['permissionDecision'], 'deny')
        body['tool_input']['command'] = f'python3 {SOURCE.parent}/cpu-reservations.py --file {self.table} --project beta active'
        result=self.m.pre_hook(self.cfg, body, 'claude')
        self.assertIn('updatedInput',result['hookSpecificOutput'])
        self.assertTrue(self.m.reservations.status(self.table)['beta']['active'])
        self.table.write_text(self.table.read_text().replace('| beta | 2 | 2,3 | true','| beta | 2 | 2,3 | false'))
        body['tool_input']['command'] += ' && make -j2'
        self.assertEqual(self.m.pre_hook(self.cfg, body, 'claude')['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_bad_table_blocks_project_tools_but_not_unrelated_projects(self):
        self.table.write_text('broken')
        body = {'tool_name': 'Bash', 'cwd': str(self.root/'alpha'), 'tool_input': {'command': 'make'}}
        self.assertEqual(self.m.pre_hook(self.cfg, body, 'claude')['hookSpecificOutput']['permissionDecision'], 'deny')
        body['cwd'] = str(self.root/'unrelated')
        self.assertEqual(self.m.pre_hook(self.cfg, body, 'claude'), {})

    def test_usage_counts_only_owned_cpu_time(self):
        previous = {'time': 0, 'usage': {'a': {'project':'alpha','cpu_ns':2_000_000_000}}}
        current = {'time': 60, 'usage': {'a': {'project':'alpha','cpu_ns':62_000_000_000},
                                       'b': {'project':'beta','cpu_ns':0}}}
        result = self.m.utilization(previous, current)
        self.assertAlmostEqual(result['alpha']['cpu_equivalents'], 1.0)
        self.assertEqual(result['beta']['cpu_equivalents'], 0)
        current['usage'] = {}
        self.assertFalse(self.m.utilization(previous,current)['alpha']['complete'])

    def test_usage_does_not_charge_unknown_baselines_or_impossible_work(self):
        previous = {'time': 60, 'usage': {}}
        current = {'time': 120, 'usage': {'old': {'project':'alpha','cpu_ns':360_000_000_000}}}
        self.assertEqual(self.m.utilization(previous,current)['alpha'],
                         {'cpu_equivalents':0.0,'complete':False})
        self.assertEqual(self.m.bounded_usage({'cpu_equivalents':11.42,'complete':True},4),
                         {'cpu_equivalents':None,'complete':False})

    def test_review_requires_real_evidence_and_next_action(self):
        with self.assertRaises(ValueError): self.m.review(self.cfg, 'alpha', 'dependency', '', self.root/'missing')
        evidence=self.root/'lane.md';evidence.write_text('Blocked on integration lock; next batch queued.')
        self.m.review(self.cfg, 'alpha', 'dependency', 'run batch after integration lock releases', evidence)
        review=json.loads((self.cfg['runtime']/'alpha.review.json').read_text())
        self.assertIn('next',review)

    def test_worker_does_not_run_separate_utilization_review(self):
        body={'agent_id':'worker','cwd':str(self.root/'alpha'),'hook_event_name':'PostToolUse'}
        with patch.object(self.m,'sample') as sampler:
            self.assertEqual(self.m.feedback_hook(self.cfg,body),{})
            sampler.assert_not_called()

    def test_strict_review_checks_every_lane_and_real_service_start(self):
        brief = self.root/'lane.md'
        self.cfg['projects']['alpha']['refill_review'] = {
            'brief': str(brief), 'lanes': ['build', 'timing'],
        }
        now = self.m.time.time()
        self.m.atomic(self.cfg['runtime']/'alpha.feedback.json', {'last': now-1, 'pending': True})
        blocked = {'state': 'blocked', 'dependency': 'quiet sibling is busy',
                   'owner': 'timing owner', 'next': 'run when sibling drains', 'evidence': 'timing preflight'}
        launch = {'state': 'started', 'unit': 'alpha-build.service', 'invocation': 'a'*32}

        def submit(lanes):
            brief.write_text('```cpu-refill-review\n' + json.dumps(lanes) + '\n```\n')
            self.m.review(self.cfg, 'alpha', 'per-lane', 'follow lane actions', brief)

        with self.assertRaisesRegex(ValueError, 'every configured lane'):
            submit({'timing': blocked})
        with self.assertRaisesRegex(ValueError, 'ready lane'):
            submit({'timing': blocked, 'build': {'state': 'ready'}})
        with self.assertRaisesRegex(ValueError, 'dependency, owner'):
            submit({'timing': {**blocked, 'owner': ''}, 'build': launch})
        info = {'InvocationID': 'a'*32, 'ExecMainStartTimestampMonotonic': '0', 'AllowedCPUs': '0'}
        with patch.object(self.m, 'unit_infos', return_value={'alpha-build.service': info}):
            with self.assertRaisesRegex(ValueError, 'payload start'):
                submit({'timing': blocked, 'build': launch})
            info['ExecMainStartTimestampMonotonic'] = str(int(self.m.time.monotonic()*1e6))
            with self.assertRaisesRegex(ValueError, 'admission record'):
                submit({'timing': blocked, 'build': launch})
            self.m.atomic(self.cfg['runtime']/'service-admissions'/'alpha-build.service.json',
                          {'project': 'alpha', 'invocation': 'a'*32, 'cpus': [0]})
            submit({'timing': blocked, 'build': launch})
            receipt = json.loads((self.cfg['runtime']/'alpha.review.json').read_text())
            info.update(ActiveState='failed',SubState='failed')
            with self.assertRaisesRegex(ValueError,'alpha-build.service.*failed/failed.*terminal'):
                submit({'timing':blocked,'build':{**launch,'state':'running'}})
            self.assertEqual(receipt['blocked_lanes'], {'timing': blocked})
            self.assertEqual(receipt['services'][0]['lane'], 'build')
            submit({'timing': blocked, 'build': blocked, 'independent-fixture': launch})
            receipt = json.loads((self.cfg['runtime']/'alpha.review.json').read_text())
            self.assertEqual(receipt['services'][0]['lane'], 'independent-fixture')
            info.update(ActiveState='active', SubState='exited')
            with self.assertRaisesRegex(ValueError, 'active/exited'):
                submit({'timing': blocked, 'build': {**launch, 'state': 'running'}})
            info['SubState'] = 'running'
            submit({'timing': blocked, 'build': {**launch, 'state': 'running'}})
            (self.cfg['runtime']/'service-admissions'/'alpha-build.service.json').unlink()
            with patch.object(self.m, 'time') as clock:
                clock.time.return_value = now + 30
                clock.monotonic.return_value = int(info['ExecMainStartTimestampMonotonic'])/1e6 + 30
                self.m.atomic(self.cfg['runtime']/'alpha.feedback.json',
                              {'last':now-1, 'pending':True, 'monotonic':clock.monotonic.return_value-10})
                submit({'timing': blocked, 'build': {**launch, 'state': 'running'}})
            receipt = json.loads((self.cfg['runtime']/'alpha.review.json').read_text())
            self.assertEqual(receipt['services'][0]['admission_evidence'], 'existing_live_job')

    def test_systemd_249_queued_jobs_table_is_supported(self):
        rows=self.m.queued_jobs('829555 alpha-next.service start waiting\n737762 other.service stop running\n')
        self.assertEqual(rows[0]['unit'],'alpha-next.service')
        self.assertEqual(rows[0]['type'],'start')
        self.assertEqual(self.m.queued_jobs('[{"unit":"alpha-next.service","type":"start"}]'),
                         [{'unit':'alpha-next.service','type':'start'}])

    def test_live_census_cache_invalidated_immediately_by_table_change(self):
        with patch.object(self.m,'holders',return_value=[]) as live:
            self.m.checked_conflicts(self.cfg,'alpha',{0})
            self.m.checked_conflicts(self.cfg,'alpha',{0})
            self.assertEqual(live.call_count,1)
            self.table.write_text(self.table.read_text().replace('| alpha | 2 | 0,1','| alpha | 1 | 1'))
            live.return_value=[{'project':'beta','unit':'beta-still-live.service','cpus':[1]}]
            with self.assertRaises(ValueError): self.m.checked_conflicts(self.cfg,'alpha',{1})
            self.assertEqual(live.call_count,2)

    def test_wrong_owner_and_explicit_scope_escape_are_rejected(self):
        body={'tool_name':'Bash','cwd':str(self.root/'alpha'),'tool_input':{}}
        for command in ['systemd-run --user --scope make',
                        'systemd-run --user --unit=beta-work make',
                        f'python3 {SOURCE.parent}/cpu-reservations.py --file {self.table} --project beta inactive']:
            body['tool_input']['command']=command
            self.assertEqual(self.m.pre_hook(self.cfg,body,'claude')['hookSpecificOutput']['permissionDecision'],'deny')
        body['tool_input']['command']='cpu-enforce audit'
        body['cwd']=str(self.root/'beta')
        with patch.object(self.m,'sample',return_value={'projects':{}}):
            self.assertIn('updatedInput',self.m.pre_hook(self.cfg,body,'claude')['hookSpecificOutput'])

    def test_due_review_blocks_stop_until_evidenced_acknowledgement(self):
        self.cfg['runtime'].mkdir()
        state=self.cfg['runtime']/'alpha.feedback.json'
        now=time.time()
        self.m.atomic(state,{'last':now-901,'pending':False})
        body={'cwd':str(self.root/'alpha'),'hook_event_name':'PostToolUse'}
        with patch.object(self.m.time,'time',return_value=now), \
             patch.object(self.m,'sample',return_value={'projects':{'alpha':{'active':True,'available':2,'cpu_equivalents':0.5}}}):
            response=self.m.feedback_hook(self.cfg,body)
            self.assertLess(len(response['hookSpecificOutput']['additionalContext']),600)
            body['hook_event_name']='Stop'
            self.assertEqual(self.m.feedback_hook(self.cfg,body)['decision'],'block')
            body['stop_hook_active']=True
            self.assertEqual(self.m.feedback_hook(self.cfg,body)['decision'],'block')
        evidence=self.root/'lane.md';evidence.write_text('Waiting on a live integration lock; next target identified.')
        os.utime(evidence, (now + 1, now + 1))
        with patch.object(self.m.time, 'time', return_value=now + 1):
            self.m.review(self.cfg,'alpha','lock','launch target when integration lock releases',evidence)
        self.assertEqual(self.m.feedback_hook(self.cfg,body),{})
        with self.assertRaises(ValueError):
            self.m.review(self.cfg,'alpha','lock','retry',self.table)

    def test_stop_catches_due_review_without_a_recent_post_tool(self):
        self.cfg['runtime'].mkdir()
        self.m.atomic(self.cfg['runtime']/'alpha.feedback.json',{'last':time.time()-901,'pending':False})
        body={'cwd':str(self.root/'alpha'),'hook_event_name':'Stop'}
        with patch.object(self.m,'sample',return_value={'projects':{'alpha':{'active':True}}}):
            self.assertEqual(self.m.feedback_hook(self.cfg,body)['decision'],'block')

    def test_side_chat_does_not_inherit_the_leads_pending_review(self):
        self.cfg['projects']['alpha']['review_owner'] = 'lead-session'
        self.m.atomic(self.cfg['runtime']/'alpha.feedback.json',
                      {'last': time.time(), 'pending': True})
        body = {'cwd': str(self.root/'alpha'), 'hook_event_name': 'Stop', 'session_id': 'side-session'}
        self.assertEqual(self.m.feedback_hook(self.cfg, body), {})
        self.assertEqual(self.m.feedback_hook(self.cfg, {**body,'session_id':'lead-session'})['decision'], 'block')

    def test_active_lead_gets_planning_prompt_before_first_periodic_review(self):
        self.cfg['projects']['alpha']['review_owner'] = 'lead-session'
        body = {'cwd':str(self.root/'alpha'), 'hook_event_name':'PostToolUse', 'session_id':'lead-session'}
        with patch.object(self.m,'sample'):
            self.assertEqual(self.m.feedback_hook(self.cfg,{**body,'session_id':'side-chat'}), {})
            first = self.m.feedback_hook(self.cfg,body)
            self.assertIn('cpu-utilization',first['hookSpecificOutput']['additionalContext'])
            self.assertIn('independent stages inside a launcher',first['hookSpecificOutput']['additionalContext'])
            self.assertEqual(self.m.feedback_hook(self.cfg,body), {})

    def test_completion_opens_review_before_timer_once_and_uses_release_time(self):
        self.cfg['projects']['alpha']['refill_review'] = {'brief': str(self.root/'lane.md'), 'lanes': ['build']}
        now = time.time()
        state = self.cfg['runtime']/'alpha.feedback.json'
        self.m.atomic(state, {'last': now-20, 'pending': False})
        self.m.atomic(self.cfg['runtime']/'alpha.capacity.json',
                      {'time': now-1, 'monotonic': 15, 'unit': 'alpha-build.service'})
        body = {'cwd': str(self.root/'alpha'), 'hook_event_name': 'PostToolUse'}
        row = {'active': True, 'available': 2, 'cpu_equivalents': 0.5}
        with patch.object(self.m, 'sample', return_value={'projects': {'alpha': row}}) as sample:
            first = self.m.feedback_hook(self.cfg,body)['hookSpecificOutput']['additionalContext']
            self.assertIn('alpha-build.service',first)
            self.assertIn('independent stages inside a launcher',first)
            self.assertEqual(json.loads(state.read_text())['monotonic'], 15)
            self.assertEqual(self.m.feedback_hook(self.cfg, body), {})
            self.assertEqual(sample.call_count, 1)
            self.m.atomic(self.cfg['runtime']/'alpha.capacity.json',
                          {'time': now, 'monotonic': 16, 'unit': 'alpha-second.service','cpus':[1]})
            context = self.m.feedback_hook(self.cfg, body)['hookSpecificOutput']['additionalContext']
            self.assertIn('alpha-second.service', context)
            self.assertIn('CPU 1',context)
            self.assertIn('successor',context)
            self.assertLess(len(context),len(first)/2)
            pending = json.loads(state.read_text())
            self.assertEqual(pending['release']['monotonic'], 16)
            self.assertEqual(pending['monotonic'], 15, 'keep launches since the earlier unresolved notice')
            self.assertEqual(self.m.feedback_hook(self.cfg, body), {})
            body['hook_event_name'] = 'Stop'
            self.assertEqual(self.m.feedback_hook(self.cfg, body)['decision'], 'block')
            # An earlier review may complete concurrently with the new notice.
            self.m.atomic(self.cfg['runtime']/'alpha.review.json',
                          {'time': now+100, 'review_for': now-20})
            self.assertEqual(self.m.feedback_hook(self.cfg, body)['decision'], 'block')

    def test_new_measured_shortfall_opens_one_early_lead_review(self):
        now=time.time()
        self.cfg['projects']['alpha']['review_owner']='owner'
        state=self.cfg['runtime']/'alpha.feedback.json'
        self.m.atomic(state,{'last':now-90,'planning_owner':'owner','pending':False})
        proof={'status':'missed','full_window':False,'seconds':61,'capacity_cpu_s':122,
               'owned_min_s':35,'idle_min_s':60,'target':1.0}
        row={'active':True,'available':2,'cpu_equivalents':0.6,'allocation':proof}
        latest={'time':now,'projects':{'alpha':row},'measured_at':now}
        self.m.atomic(self.cfg['runtime']/'latest.json',latest)
        body={'cwd':str(self.root/'alpha'),'session_id':'owner','hook_event_name':'PostToolUse'}
        with patch.object(self.m,'sample',return_value=latest):
            alert=self.m.feedback_hook(self.cfg,body)
            self.assertIn('Measured allocation shortfall',alert['hookSpecificOutput']['additionalContext'])
            self.assertEqual(self.m.feedback_hook(self.cfg,body),{})
        evidence=self.root/'brief.md'
        evidence.write_text('Next admitted batch launched.')
        os.utime(evidence,(now+2,now+2))
        self.m.atomic(self.cfg['runtime']/'latest.json',
                      {'time':time.time(),'projects':{'alpha':{'allocation':{'status':'unproven'}}}})
        self.m.review(self.cfg,'alpha','refill','verify successor',evidence)
        receipt=json.loads((self.cfg['runtime']/'alpha.review.json').read_text())
        self.assertEqual(receipt['allocation_at_trigger']['status'],'missed')
        self.assertEqual(receipt['allocation']['status'],'unproven')

    def test_unanswered_review_still_delivers_measured_shortfall_once(self):
        now=time.time()
        self.cfg['projects']['alpha']['review_owner']='owner'
        root=self.cfg['runtime']
        self.m.atomic(root/'alpha.feedback.json',{'last':now-950,'monotonic':12,'pending':True,
                                                 'planning_owner':'owner'})
        proof={'status':'missed','full_window':True,'seconds':905,'capacity_cpu_s':1810,
               'owned_min_s':900,'idle_min_s':800,'target':1.0}
        row={'active':True,'available':2,'cpu_equivalents':1,'allocation':proof}
        latest={'time':now,'projects':{'alpha':row}}
        self.m.atomic(root/'latest.json',latest)
        body={'cwd':str(self.root/'alpha'),'session_id':'owner','hook_event_name':'PostToolUse'}
        with patch.object(self.m,'sample',return_value=latest):
            alert=self.m.feedback_hook(self.cfg,body)
            self.assertIn('Measured allocation shortfall',alert['hookSpecificOutput']['additionalContext'])
            self.assertEqual(self.m.feedback_hook(self.cfg,body),{})
        state=json.loads((root/'alpha.feedback.json').read_text())
        self.assertEqual(state['monotonic'],12)
        self.assertEqual(state['last'],now-950)

    def test_waiter_uses_same_shortfall_rate_limit_as_feedback(self):
        root=self.cfg['runtime']
        root.mkdir(exist_ok=True)
        self.m.atomic(root/'latest.json',{'time':1000,'projects':{'alpha':{'allocation':{'status':'missed'}}}})
        self.assertTrue(self.m.shortfall_due(root,'alpha',{'last':930},1000))
        self.assertFalse(self.m.shortfall_due(root,'alpha',{'last':930,'shortfall_notice':999},1000))
        self.assertFalse(self.m.shortfall_due(root,'alpha',{'last':1070},1180))
        self.assertFalse(self.m.shortfall_due(root,'beta',{'last':930},1000))

    def test_review_can_prove_a_short_collected_service_started(self):
        unit = 'alpha-short.service'
        invocation = 'b'*32
        brief = self.root/'lane.md'
        policy = {'brief': str(brief), 'lanes': ['build']}
        brief.write_text('```cpu-refill-review\n' + json.dumps({'build': {
            'state': 'started', 'unit': unit, 'invocation': invocation}}) + '\n```\n')
        admissions = self.cfg['runtime']/'service-admissions'/(unit+'.json')
        self.m.atomic(admissions, {'project': 'alpha', 'invocation': invocation, 'cpus': [0]})
        event = json.dumps({'__MONOTONIC_TIMESTAMP': '2500000'})
        with patch.object(self.m, 'unit_infos', return_value={}), \
             patch.object(self.m.subprocess, 'check_output', return_value=event) as query:
            services, _ = self.m.verify_refill(self.cfg, 'alpha', policy, brief, {'monotonic': 1})
            service, = services
            self.assertEqual(service['start_evidence'], 'journal_started_event')
            self.assertEqual(service['started_monotonic'], 2.5)
            self.assertIn('USER_INVOCATION_ID='+invocation, query.call_args.args[0])

    def test_journal_started_id_does_not_prove_a_condition_skipped_payload(self):
        output = '\n'.join(json.dumps(row) for row in [
            {'UNIT_RESULT':'exec-condition','__MONOTONIC_TIMESTAMP':'1500000'},
            {'__MONOTONIC_TIMESTAMP':'1600000'},
        ])
        with patch.object(self.m.subprocess, 'check_output', return_value=output):
            self.assertEqual(self.m.journal_start('alpha-refused.service','b'*32), '')

    def test_broken_configuration_blocks_registered_root_only(self):
        self.config.write_text('broken')
        (self.root/'roots.json').write_text(json.dumps([str(self.root/'alpha')]))
        for directory,code in [('alpha',2),('unrelated',0)]:
            body={'tool_name':'Bash','hook_event_name':'PreToolUse','cwd':str(self.root/directory),
                  'tool_input':{'command':'pwd'}}
            p=subprocess.run([sys.executable,str(SOURCE),'--config',str(self.config),'hook','--provider','codex'],
                input=json.dumps(body),capture_output=True,text=True)
            self.assertEqual(p.returncode,code)


if __name__=='__main__': unittest.main()
