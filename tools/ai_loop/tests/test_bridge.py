"""Behavior tests use real Git repositories; only desktop transport is a fixture."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock
import uuid

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE))
try:
    from core import Bridge, BridgeError, git, read_json, atomic_json
except ImportError:
    Bridge = None


def raw_git(repo, *args):
    result = subprocess.run(
        ['git', '-c', 'core.quotepath=false', '-C', str(repo), *args],
        capture_output=True, encoding='utf-8', errors='strict', check=True,
        env={**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'},
    )
    return result.stdout.strip()


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(Bridge, 'Bridge implementation is not present yet')
        temp_root = SOURCE.parents[1] / '.ai-loop' / 'selftests'
        temp_root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='中文 空格-', dir=temp_root)
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / '主仓库'
        self.repo.mkdir()
        raw_git(self.repo, 'init', '-b', 'main')
        raw_git(self.repo, 'config', 'user.name', 'Bridge Test')
        raw_git(self.repo, 'config', 'user.email', 'bridge-test@example.invalid')
        (self.repo / '.gitignore').write_text('.ai-loop/\n__pycache__/\n', encoding='utf-8')
        (self.repo / 'src').mkdir()
        (self.repo / 'src' / '中文 文件.py').write_text('VALUE = 1\n', encoding='utf-8')
        (self.repo / 'tests').mkdir()
        (self.repo / 'tests' / 'test_existing.py').write_text('assert True\n', encoding='utf-8')
        (self.repo / 'tools' / 'ai_loop').mkdir(parents=True)
        self.policy = {
            'tests': {
                'pass': {'argv': ['{python}', '-X', 'utf8', '-c', 'print("宿主通过")'], 'timeout_seconds': 10},
                'fail': {'argv': ['{python}', '-c', 'raise SystemExit(7)'], 'timeout_seconds': 10},
                'slow': {'argv': ['{python}', '-c', 'import time; time.sleep(1.5)'], 'timeout_seconds': 10},
                'timeout': {'argv': ['{python}', '-c', 'import time; time.sleep(9)'], 'timeout_seconds': 0.3},
                'flood': {'argv': ['{python}', '-c', 'print("x" * 100000); print("TAIL")'], 'timeout_seconds': 10},
            },
            'task_timeout_seconds': 120,
            'log_tail_bytes': 4096,
        }
        self.policy_file = self.repo / 'tools' / 'ai_loop' / 'policy.json'
        self.policy_file.write_text(json.dumps(self.policy), encoding='utf-8')
        raw_git(self.repo, 'add', '.')
        raw_git(self.repo, 'commit', '-m', 'fixture baseline')
        self.bridge = Bridge(self.repo)
        self.worktree = Path(self.bridge.create_worktree('test')['worktree'])
        self.session = str(uuid.uuid4())
        # Transport fixture is deliberately only a program accepting queue arguments.
        queue = self.repo / '.ai-loop' / 'fake_queue.py'
        queue.write_text('import sys\nprint("queued fixture")\n', encoding='utf-8')
        self.bridge.bind(str(self.worktree), self.session, check_session=False,
                         queue_argv=[sys.executable, str(queue)])
        self.addCleanup(self.wait_workers)

    def wait_workers(self):
        for child in self.bridge._children:
            child.wait(timeout=15)

    def task(self, task_id='test-task', mode='code', test_ids=None, allowed=None):
        path = self.repo / '.ai-loop' / f'{task_id}.md'
        meta = {'task_id': task_id, 'mode': mode,
                'allow_paths': allowed or ['src/'], 'deny_paths': [],
                'test_ids': test_ids or ['pass'], 'skills': []}
        path.write_text('```json\n' + json.dumps(meta, ensure_ascii=False) +
                        '\n```\n\n实现所需改动。\n', encoding='utf-8')
        return str(path)

    def dispatch(self, **kwargs):
        task = kwargs.pop('task_path', None) or self.task()
        result = self.bridge.dispatch(task, kwargs.pop('round', 1), self.session, **kwargs)
        self.wait_phase(result['run_id'], {'WAITING', 'HALTED'})
        return result['run_id']

    def wait_phase(self, run_id, phases, timeout=12):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            state = self.bridge.poll(run_id)
            if state['phase'] in phases:
                return state
            time.sleep(.05)
        self.fail(f'Timed out waiting for {phases}: {self.bridge.poll(run_id)}')

    def signal(self, target_run_id, **overrides):
        state = self.bridge.get_run(target_run_id)
        out = Path(state['output_dir'])
        result = out / f"round-{state['round']}-result.md"
        result.write_text('执行端摘要：完成。\n', encoding='utf-8')
        data = {k: state[k] for k in ('run_id', 'round', 'session_id', 'task_sha256')}
        data.update(worktree=str(self.worktree), result_sha256=hashlib.sha256(result.read_bytes()).hexdigest())
        data.update(overrides)
        atomic_json(out / f"round-{state['round']}.done", data)

    def test_chinese_staged_and_untracked_paths_are_checked(self):
        run = self.dispatch()
        (self.worktree / 'src' / '中文 文件.py').write_text('VALUE = 2\n', encoding='utf-8')
        raw_git(self.worktree, 'add', 'src/中文 文件.py')
        (self.worktree / '越界 空格.txt').write_text('forbidden', encoding='utf-8')
        changes, violations = self.bridge.inspect_changes(self.bridge.get_run(run))
        self.assertIn('src/中文 文件.py', changes)
        self.assertIn('越界 空格.txt', changes)
        self.assertTrue(any('越界 空格.txt' in v for v in violations))

    def test_existing_tests_cannot_change_even_if_allowlisted(self):
        run = self.dispatch(task_path=self.task(allowed=['tests/']))
        (self.worktree / 'tests' / 'test_existing.py').write_text('pass\n', encoding='utf-8')
        _, violations = self.bridge.inspect_changes(self.bridge.get_run(run))
        self.assertTrue(any('existing test' in v for v in violations))

    def test_path_traversal_is_rejected(self):
        with self.assertRaises(BridgeError):
            self.bridge.dispatch(self.task(allowed=['../outside/']), 1, self.session)

    def test_unknown_test_is_rejected(self):
        with self.assertRaises(BridgeError):
            self.bridge.dispatch(self.task(test_ids=['arbitrary-shell']), 1, self.session)

    def test_stale_run_id_and_forged_digest_are_rejected(self):
        run = self.dispatch()
        self.signal(run, run_id=str(uuid.uuid4()))
        with self.assertRaises(BridgeError):
            self.bridge.validate_done(self.bridge.get_run(run))
        self.signal(run, result_sha256='0' * 64)
        with self.assertRaises(BridgeError):
            self.bridge.validate_done(self.bridge.get_run(run))

    def test_signal_binds_round_session_and_task(self):
        run = self.dispatch()
        for override in ({'round': 2}, {'session_id': str(uuid.uuid4())}, {'task_sha256': '0' * 64}):
            self.signal(run, **override)
            with self.assertRaises(BridgeError):
                self.bridge.validate_done(self.bridge.get_run(run))

    def test_non_object_done_is_a_controlled_validation_error(self):
        run = self.dispatch()
        self.signal(run)
        state = self.bridge.get_run(run)
        atomic_json(Path(state['output_dir']) / 'round-1.done', [{'invalid': True}])
        with self.assertRaises(BridgeError):
            self.bridge.validate_done(state)

    def test_dispatch_retries_are_idempotent(self):
        path = self.task()
        first = self.bridge.dispatch(path, 1, self.session)
        second = self.bridge.dispatch(path, 1, self.session)
        self.assertEqual(first['run_id'], second['run_id'])
        self.wait_phase(first['run_id'], {'WAITING'})

    def test_changed_idempotency_payload_is_rejected(self):
        path = self.task()
        run = self.dispatch(task_path=path)
        Path(path).write_text(Path(path).read_text(encoding='utf-8') + 'changed', encoding='utf-8')
        with self.assertRaises(BridgeError):
            self.bridge.dispatch(path, 1, self.session)

    def test_wait_rejects_over_15_seconds(self):
        run = self.dispatch()
        with self.assertRaises(BridgeError):
            self.bridge.wait(run, 16)

    def test_long_test_returns_immediately_and_survives_new_bridge(self):
        run = self.dispatch(task_path=self.task(mode='smoke', test_ids=['slow']))
        self.signal(run)
        started = time.monotonic()
        self.bridge.verify_and_report(run)
        self.assertLess(time.monotonic() - started, .9)
        fresh = Bridge(self.repo)
        self.assertEqual(fresh.verify_and_report(run)['run_id'], run)
        result = self.wait_phase(run, {'PASSED', 'HALTED'})
        self.assertEqual(result['phase'], 'PASSED', result)
        self.assertEqual(raw_git(self.worktree, 'rev-parse', 'HEAD'), self.bridge.get_run(run)['base_head'])

    def test_smoke_checks_host_result_and_creates_artifacts(self):
        run = self.dispatch(task_path=self.task(mode='smoke'))
        self.signal(run)
        self.bridge.verify_and_report(run)
        state = self.wait_phase(run, {'PASSED', 'HALTED'})
        self.assertEqual(state['phase'], 'PASSED', state)
        for name in ('task.md', 'result.md', 'test.log', 'diff.patch', 'report.md'):
            self.assertTrue((Path(state['output_dir']) / f'round-1-{name}').is_file())
        self.assertTrue(state.get('checkpoint'))
        self.assertEqual(state['tests'][0]['exit_code'], 0)

    def test_code_empty_change_halts_before_tests(self):
        run = self.dispatch()
        self.signal(run)
        self.bridge.verify_and_report(run)
        state = self.wait_phase(run, {'HALTED', 'PASSED'})
        self.assertEqual(state['phase'], 'HALTED')
        self.assertIn('empty', state['reason'])
        self.assertFalse(state['tests'])

    def test_test_failure_is_not_reported_as_pass(self):
        run = self.dispatch(task_path=self.task(mode='smoke', test_ids=['fail']))
        self.signal(run)
        self.bridge.verify_and_report(run)
        state = self.wait_phase(run, {'FAILED', 'HALTED', 'PASSED'})
        self.assertEqual(state['phase'], 'FAILED', state)
        self.assertEqual(state['tests'][0]['exit_code'], 7)

    def test_timeout_is_recorded_and_log_keeps_tail(self):
        run = self.dispatch(task_path=self.task(mode='smoke', test_ids=['flood', 'timeout']))
        self.signal(run)
        self.bridge.verify_and_report(run)
        state = self.wait_phase(run, {'FAILED', 'HALTED'})
        self.assertTrue(state['tests'][-1]['timed_out'])
        log = (Path(state['output_dir']) / 'round-1-test.log').read_text(encoding='utf-8')
        self.assertIn('TAIL', log)
        self.assertLess(len(log.encode('utf-8')), 7000)

    def test_pause_persists_across_bridge_restart(self):
        self.bridge.pause()
        with self.assertRaises(BridgeError):
            Bridge(self.repo).dispatch(self.task(), 1, self.session)

    def test_three_rounds_are_hard_limit(self):
        with self.assertRaises(BridgeError):
            self.bridge.dispatch(self.task(), 4, self.session)

    def test_same_failure_twice_trips_circuit(self):
        task = self.task(mode='smoke', test_ids=['fail'])
        for number in (1, 2):
            run = self.dispatch(task_path=task, round=number)
            self.signal(run)
            self.bridge.verify_and_report(run)
            state = self.wait_phase(run, {'FAILED', 'HALTED'})
            if number == 1:
                self.bridge.review(run, 'retry', 'Fix the failure')
        self.assertEqual(state['phase'], 'HALTED')
        self.assertIn('repeated', state['reason'])

    def test_no_next_round_without_review(self):
        task = self.task(mode='smoke', test_ids=['fail'])
        run = self.dispatch(task_path=task)
        self.signal(run)
        self.bridge.verify_and_report(run)
        self.wait_phase(run, {'FAILED'})
        with self.assertRaises(BridgeError):
            self.bridge.dispatch(task, 2, self.session)

    def test_head_change_is_detected(self):
        run = self.dispatch()
        raw_git(self.worktree, 'commit', '--allow-empty', '-m', 'unauthorized')
        _, violations = self.bridge.inspect_changes(self.bridge.get_run(run))
        self.assertTrue(any('HEAD' in v for v in violations))

    def test_policy_change_is_detected(self):
        run = self.dispatch()
        self.policy_file.write_text('{}', encoding='utf-8')
        _, violations = self.bridge.inspect_changes(self.bridge.get_run(run))
        self.assertTrue(any('trusted' in v for v in violations))

    def test_invalid_signal_still_gets_all_audit_artifacts(self):
        run = self.dispatch()
        self.signal(run, round=2)
        state = self.wait_phase(run, {'HALTED'})
        self.assertIn('Invalid completion', state['reason'])
        for suffix in ('task.md', 'result.md', 'test.log', 'diff.patch', 'report.md'):
            self.assertTrue((Path(state['output_dir']) / ('round-1-' + suffix)).is_file(), suffix)

    def test_post_done_source_mutation_during_test_halts(self):
        self.policy['tests']['mutate'] = {
            'argv': ['{python}', '-X', 'utf8', '-c',
                     'from pathlib import Path; Path("src/中文 文件.py").write_text("VALUE = 99\\n",encoding="utf-8")'],
            'timeout_seconds': 10}
        self.policy_file.write_text(json.dumps(self.policy), encoding='utf-8')
        run = self.dispatch(task_path=self.task(test_ids=['mutate']))
        (self.worktree / 'src' / '中文 文件.py').write_text('VALUE = 2\n', encoding='utf-8')
        self.signal(run)
        self.bridge.verify_and_report(run)
        state = self.wait_phase(run, {'PASSED', 'HALTED', 'FAILED'})
        self.assertEqual(state['phase'], 'HALTED')
        self.assertIn('changed while testing', ' '.join(state['violations']))

    def test_review_rejects_post_verification_edit(self):
        run = self.dispatch()
        path = self.worktree / 'src' / '中文 文件.py'
        path.write_text('VALUE = 2\n', encoding='utf-8')
        self.signal(run)
        self.bridge.verify_and_report(run)
        self.wait_phase(run, {'PASSED'})
        path.write_text('VALUE = 3\n', encoding='utf-8')
        with self.assertRaises(BridgeError):
            self.bridge.review(run, 'approve', 'Reviewed')

    def test_host_artifacts_do_not_block_valid_approval(self):
        run = self.dispatch(task_path=self.task(mode='smoke'))
        self.signal(run)
        self.bridge.verify_and_report(run)
        self.wait_phase(run, {'PASSED'})
        result = self.bridge.review(run, 'approve', 'Reviewed host report')
        self.assertEqual(result['phase'], 'APPROVED')

    def test_staged_protected_change_hidden_by_worktree_is_rejected(self):
        run = self.dispatch(task_path=self.task(allowed=['tests/']))
        path = self.worktree / 'tests' / 'test_existing.py'
        path.write_text('pass\n', encoding='utf-8')
        raw_git(self.worktree, 'add', 'tests/test_existing.py')
        path.write_text('assert True\n', encoding='utf-8')
        changes, violations = self.bridge.inspect_changes(self.bridge.get_run(run))
        self.assertIn('tests/test_existing.py', changes)
        self.assertTrue(any('existing test' in v for v in violations))

    def test_python_runner_cannot_be_shadowed_by_worktree_module(self):
        checks = self.repo / '.ai-loop' / 'trusted-checks'
        checks.mkdir()
        (checks / 'test_actual.py').write_text('import unittest\nclass Real(unittest.TestCase):\n def test_fail(self): self.fail("real check ran")\n', encoding='utf-8')
        self.policy['tests']['runner'] = {'argv': ['{python}', '-m', 'unittest', 'discover', '-s', str(checks)], 'timeout_seconds': 10}
        self.policy_file.write_text(json.dumps(self.policy), encoding='utf-8')
        run = self.dispatch(task_path=self.task(test_ids=['runner'], allowed=['unittest.py']))
        (self.worktree / 'unittest.py').write_text('print("fake success")\n', encoding='utf-8')
        self.signal(run)
        self.bridge.verify_and_report(run)
        state = self.wait_phase(run, {'PASSED', 'FAILED', 'HALTED'})
        self.assertEqual(state['phase'], 'FAILED', state)
        self.assertIn('real check ran', state['tests'][0]['tail'])

    def test_worker_spawn_failure_is_terminal_with_audit(self):
        original = subprocess.Popen
        def spawn(argv, *args, **kwargs):
            if any(str(part).endswith('worker.py') for part in argv):
                raise OSError('test worker launch failure')
            return original(argv, *args, **kwargs)
        with mock.patch('core.subprocess.Popen', side_effect=spawn):
            result = self.bridge.dispatch(self.task(), 1, self.session)
        state = self.bridge.poll(result['run_id'])
        self.assertEqual(state['phase'], 'HALTED')
        self.assertTrue((Path(state['output_dir']) / 'round-1-report.md').is_file())

    def test_dead_worker_is_recovered_to_audited_halt(self):
        run = self.dispatch()
        state = self.bridge.get_run(run)
        state.update(phase='VERIFYING', worker_pid=2147483646, worker_started_at=time.time() - 10)
        self.bridge.save_run(state)
        result = self.wait_phase(run, {'HALTED'})
        self.assertIn('worker', result['reason'].lower())

    def test_late_worker_cannot_overwrite_new_owner(self):
        run = self.dispatch()
        stale = self.bridge.get_run(run)
        current = dict(stale, worker_token='new-owner', phase='HALTED', reason='manually halted')
        self.bridge.save_run(current)
        self.bridge.finalize(stale, 'PASSED', 'late result', [], [], '')
        self.assertEqual(self.bridge.get_run(run)['reason'], 'manually halted')

    def test_missing_task_still_preserves_trusted_original_and_reports(self):
        run = self.dispatch()
        state = self.bridge.get_run(run)
        (Path(state['output_dir']) / 'round-1-task.md').unlink()
        self.bridge.finalize(state, 'HALTED', 'task missing', [], ['task missing'], '')
        private = self.bridge.run_path(run).parent
        self.assertTrue((private / 'round-1-report.md').is_file())
        self.assertIn('固定完工协议', (private / 'round-1-task.md').read_text(encoding='utf-8'))
        self.assertEqual(self.bridge.get_run(run)['phase'], 'HALTED')

    def test_second_round_without_new_change_is_empty(self):
        task = self.task(test_ids=['fail'])
        run = self.dispatch(task_path=task)
        (self.worktree / 'src' / '中文 文件.py').write_text('VALUE = 2\n', encoding='utf-8')
        self.signal(run)
        self.bridge.verify_and_report(run)
        self.wait_phase(run, {'FAILED'})
        self.bridge.review(run, 'retry', 'Fix it')
        second = self.dispatch(task_path=task, round=2)
        self.signal(second)
        self.bridge.verify_and_report(second)
        state = self.wait_phase(second, {'HALTED', 'FAILED'})
        self.assertEqual(state['phase'], 'HALTED')
        self.assertIn('empty', state['reason'])

    def test_unrelated_ignored_file_modification_is_rejected(self):
        state_path = self.worktree / '.ai-loop' / 'STATE.md'
        state_path.parent.mkdir(exist_ok=True)
        state_path.write_text('trusted state', encoding='utf-8')
        run = self.dispatch(task_path=self.task(mode='smoke'))
        state_path.write_text('silently changed', encoding='utf-8')
        _, violations = self.bridge.inspect_changes(self.bridge.get_run(run))
        self.assertTrue(any('ignored' in v for v in violations))

    def test_valid_signal_after_deadline_is_rejected(self):
        run = self.dispatch()
        self.signal(run)
        state = self.bridge.get_run(run)
        state['deadline'] = time.time() - 1
        self.bridge.save_run(state)
        with self.assertRaises(BridgeError):
            self.bridge.verify_and_report(run)

    def test_lexical_parent_traversal_is_rejected_without_hanging(self):
        snippet = 'from pathlib import Path; from core import no_links; no_links(Path("C:/a/x/../b/c"),Path("C:/a/b"))'
        try:
            result = subprocess.run([sys.executable, '-X', 'utf8', '-c', snippet], cwd=SOURCE,
                                    capture_output=True, encoding='utf-8', timeout=2)
        except subprocess.TimeoutExpired:
            self.fail('Path traversal hung the boundary validator')
        self.assertNotEqual(result.returncode, 0)


class MCPTests(unittest.TestCase):
    def test_stdio_protocol_has_only_fixed_tools_and_rejects_extra_arguments(self):
        script = SOURCE / 'bridge.py'
        self.assertTrue(script.is_file(), 'MCP entry point is not implemented yet')
        with tempfile.TemporaryDirectory(dir=SOURCE.parents[1] / '.ai-loop') as temp:
            requests = [
                {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2024-11-05'}},
                {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
                {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'status', 'arguments': {}}},
                {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': 'status', 'arguments': {'command': 'whoami'}}},
                {'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call', 'params': {'name': 'shell', 'arguments': {}}},
            ]
            result = subprocess.run([sys.executable, '-X', 'utf8', '-B', str(script), '--repo', temp, '--stdio'],
                                    input=''.join(json.dumps(r) + '\n' for r in requests),
                                    text=True, encoding='utf-8', capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            replies = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual([r['id'] for r in replies], [1, 2, 3, 4, 5])
            names = {t['name'] for t in replies[1]['result']['tools']}
            self.assertEqual(names, {'dispatch', 'poll', 'wait', 'verify_and_report', 'review', 'pause', 'resume', 'status'})
            self.assertFalse(replies[2]['result'].get('isError', False))
            self.assertTrue(replies[3]['result']['isError'])
            self.assertTrue(replies[4]['result']['isError'])


class SessionSafetyTests(unittest.TestCase):
    def setUp(self):
        import core
        self.verify = getattr(core, 'verify_session_metadata', None)
        self.assertTrue(callable(self.verify), 'Session safety verification is not implemented')
        self.temp = tempfile.TemporaryDirectory(dir=SOURCE.parents[1] / '.ai-loop')
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.worktree = self.home / 'worktree'
        self.worktree.mkdir()
        self.sid = str(uuid.uuid4())

    def record(self, cwd, policy):
        con = sqlite3.connect(self.home / 'state_5.sqlite')
        con.execute('CREATE TABLE threads (id TEXT, cwd TEXT, sandbox_policy TEXT)')
        con.execute('INSERT INTO threads VALUES (?, ?, ?)', (self.sid, str(cwd), json.dumps(policy)))
        con.commit()
        con.close()

    def test_unrestricted_desktop_session_is_refused(self):
        self.record(self.worktree, {'type': 'disabled'})
        with self.assertRaises(BridgeError):
            self.verify(self.home, self.sid, self.worktree)

    def test_wrong_desktop_directory_is_refused(self):
        self.record(self.home, {'type': 'workspace-write'})
        with self.assertRaises(BridgeError):
            self.verify(self.home, self.sid, self.worktree)

    def test_safe_desktop_metadata_is_accepted(self):
        self.record(self.worktree, {'type': 'workspace-write', 'writable_roots': [str(self.worktree)]})
        result = self.verify(self.home, self.sid, self.worktree)
        self.assertEqual(result['sandbox_type'], 'workspace-write')


if __name__ == '__main__':
    unittest.main()
