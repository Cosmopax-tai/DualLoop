"""Behavior tests use real Git repositories; only desktop transport is a fixture."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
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


def cleanup_dir(path):
    """Remove temporary repositories cleanly on Windows even when Git objects are read-only."""
    def _clear_readonly(func, target, _exc):
        os.chmod(target, stat.S_IWRITE)
        func(target)
    if Path(path).exists():
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_clear_readonly)
        else:
            shutil.rmtree(path, onerror=_clear_readonly)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(Bridge, 'Bridge implementation is not present yet')
        temp_root = SOURCE.parents[1] / '.ai-loop' / 'selftests'
        temp_root.mkdir(parents=True, exist_ok=True)
        self.temp_dir = Path(tempfile.mkdtemp(prefix='中文 空格-', dir=temp_root))
        self.addCleanup(cleanup_dir, self.temp_dir)
        self.repo = self.temp_dir / '主仓库'
        self.repo.mkdir()
        raw_git(self.repo, 'init', '-b', 'main')
        raw_git(self.repo, 'config', 'user.name', 'Bridge Test')
        raw_git(self.repo, 'config', 'user.email', 'bridge-test@example.invalid')
        (self.repo / '.gitignore').write_text('.ai-loop/\n__pycache__/\nnode_modules/\n', encoding='utf-8')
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
        state_path = self.worktree / '.ai-loop' / 'STATE.md'
        state_path.parent.mkdir(exist_ok=True)
        state_path.write_text('# Test project handoff\n', encoding='utf-8')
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

    def test_oversized_handoff_state_is_rejected(self):
        (self.worktree / '.ai-loop' / 'STATE.md').write_text('line\n' * 201, encoding='utf-8')
        with self.assertRaises(BridgeError):
            self.bridge.dispatch(self.task(), 1, self.session)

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

    def test_non_ailoop_ignored_caches_do_not_trigger_violation_while_state_tampering_does(self):
        run = self.dispatch(task_path=self.task(mode='smoke'))
        (self.worktree / 'node_modules' / 'pkg').mkdir(parents=True)
        (self.worktree / 'node_modules' / 'pkg' / 'index.js').write_text('export {}\n', encoding='utf-8')
        (self.worktree / '__pycache__').mkdir(exist_ok=True)
        (self.worktree / '__pycache__' / 'mod.pyc').write_bytes(b'0123')
        _, violations = self.bridge.inspect_changes(self.bridge.get_run(run))
        self.assertEqual(violations, [])
        (self.worktree / '.ai-loop' / 'STATE.md').write_text('tampered\n', encoding='utf-8')
        _, violations = self.bridge.inspect_changes(self.bridge.get_run(run))
        self.assertTrue(any('.ai-loop/STATE.md' in v for v in violations))

    def test_poll_waiting_deadline_without_done_halts_with_desktop_timeout(self):
        run = self.dispatch(task_path=self.task(mode='smoke'))
        state = self.bridge.get_run(run)
        state['deadline'] = time.time() - 1
        self.bridge.save_run(state)
        halted = self.wait_phase(run, {'HALTED'})
        self.assertIn('Desktop timeout', halted['reason'])

    def test_dispatch_accepts_bound_worktree_requests_and_rejects_traversal(self):
        wt_req = self.worktree / '.ai-loop' / 'requests' / 'wt-smoke.md'
        wt_req.parent.mkdir(parents=True, exist_ok=True)
        meta = {'task_id': 'wt-smoke', 'mode': 'smoke', 'allow_paths': [], 'deny_paths': [],
                'test_ids': ['pass'], 'skills': []}
        wt_req.write_text('```json\n' + json.dumps(meta) + '\n```\n\nWorktree request.\n', encoding='utf-8')
        res = self.bridge.dispatch('.ai-loop/requests/wt-smoke.md', 1, self.session)
        self.wait_phase(res['run_id'], {'WAITING'})
        self.signal(res['run_id'])
        self.bridge.verify_and_report(res['run_id'])
        done = self.wait_phase(res['run_id'], {'PASSED', 'HALTED'})
        self.assertEqual(done['phase'], 'PASSED', done)
        outside = self.worktree / '.ai-loop' / 'outside-requests.md'
        outside.write_text(wt_req.read_text(encoding='utf-8'), encoding='utf-8')
        with self.assertRaises(BridgeError):
            self.bridge.dispatch(str(outside), 1, self.session)
        with self.assertRaises(BridgeError):
            self.bridge.dispatch('../outside.md', 1, self.session)

    def test_report_inlines_executor_summary_and_truncates_when_oversized(self):
        run = self.dispatch(task_path=self.task(mode='smoke'))
        state = self.bridge.get_run(run)
        out = Path(state['output_dir'])
        result = out / 'round-1-result.md'
        long_summary = 'SUMMARY_HEAD\n' + ('A' * 17000) + '\nSUMMARY_TAIL'
        result.write_text(long_summary, encoding='utf-8')
        data = {k: state[k] for k in ('run_id', 'round', 'session_id', 'task_sha256')}
        data.update(worktree=str(self.worktree), result_sha256=hashlib.sha256(result.read_bytes()).hexdigest())
        atomic_json(out / 'round-1.done', data)
        self.bridge.verify_and_report(run)
        done = self.wait_phase(run, {'PASSED', 'HALTED'})
        self.assertEqual(done['phase'], 'PASSED', done)
        report = (self.bridge.run_path(run).parent / 'round-1-report.md').read_text(encoding='utf-8')
        self.assertIn('## Executor summary', report)
        self.assertIn('SUMMARY_HEAD', report)
        self.assertIn('Truncated in report', report)
        self.assertNotIn('SUMMARY_TAIL', report)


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
            self.assertEqual(names, {
                'dispatch', 'poll', 'wait', 'verify_and_report', 'review', 'pause', 'resume', 'status',
                'ensure_worktree', 'bind_session', 'handoff_session', 'integrate_approved',
            })
            self.assertFalse(replies[2]['result'].get('isError', False))
            self.assertTrue(replies[3]['result']['isError'])
            self.assertTrue(replies[4]['result']['isError'])
            for forbidden in ('recover', 'worktree_clean', 'worktree_reset'):
                req = {'jsonrpc': '2.0', 'id': 99, 'method': 'tools/call',
                       'params': {'name': forbidden, 'arguments': {}}}
                chk = subprocess.run(
                    [sys.executable, '-X', 'utf8', '-B', str(script), '--repo', temp, '--stdio'],
                    input=json.dumps(req) + '\n', text=True, encoding='utf-8',
                    capture_output=True, timeout=10,
                )
                self.assertEqual(chk.returncode, 0, chk.stderr)
                reply = json.loads(chk.stdout.splitlines()[0])
                self.assertTrue(reply['result']['isError'], forbidden)

    def test_stdio_protocol_handles_null_params_null_arguments_and_bad_utf8(self):
        script = SOURCE / 'bridge.py'
        with tempfile.TemporaryDirectory(dir=SOURCE.parents[1] / '.ai-loop') as temp:
            payload = (
                json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'ping', 'params': None}).encode('utf-8') + b'\n' +
                json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': None}).encode('utf-8') + b'\n' +
                json.dumps({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'status', 'arguments': None}}).encode('utf-8') + b'\n' +
                json.dumps({'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': []}).encode('utf-8') + b'\n' +
                b'\xff\xfe\n' +
                json.dumps({'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call', 'params': {'name': 'status', 'arguments': {}}}).encode('utf-8') + b'\n'
            )
            result = subprocess.run([sys.executable, '-X', 'utf8', '-B', str(script), '--repo', temp, '--stdio'],
                                    input=payload, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))
            replies = [json.loads(line) for line in result.stdout.decode('utf-8').splitlines()]
            self.assertEqual([r.get('id') for r in replies], [1, 2, 3, 4, None, 5])
            self.assertEqual(replies[0]['result'], {})
            self.assertFalse(replies[2]['result'].get('isError', False))
            self.assertEqual(replies[3]['error']['code'], -32600)
            self.assertEqual(replies[4]['error']['code'], -32600)
            self.assertFalse(replies[5]['result'].get('isError', False))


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

    def test_new_managed_profile_with_scoped_write_is_accepted(self):
        self.record(self.worktree, {'type': 'managed', 'file_system': {'type': 'restricted', 'entries': [
            {'path': {'type': 'special', 'value': {'kind': 'root'}}, 'access': 'read'},
            {'path': {'type': 'path', 'path': str(self.worktree)}, 'access': 'write'},
            {'path': {'type': 'special', 'value': {'kind': 'tmpdir'}}, 'access': 'write'},
        ]}})
        self.assertEqual(self.verify(self.home, self.sid, self.worktree)['sandbox_type'], 'workspace-write')

    def test_managed_profile_writing_outside_worktree_is_refused(self):
        self.record(self.worktree, {'type': 'managed', 'file_system': {'type': 'restricted', 'entries': [
            {'path': {'type': 'path', 'path': str(self.home)}, 'access': 'write'},
        ]}})
        with self.assertRaises(BridgeError):
            self.verify(self.home, self.sid, self.worktree)

    def test_managed_profile_with_own_visualization_dir_is_accepted(self):
        vis = self.home / 'visualizations' / '2026' / '12' / '02' / self.sid
        self.record(self.worktree, {'type': 'managed', 'file_system': {'type': 'restricted', 'entries': [
            {'path': {'type': 'path', 'path': str(self.worktree)}, 'access': 'write'},
            {'path': {'type': 'path', 'path': str(vis)}, 'access': 'write'},
        ]}})
        self.assertEqual(self.verify(self.home, self.sid, self.worktree)['sandbox_type'], 'workspace-write')

    def test_managed_profile_with_other_session_visualization_dir_is_refused(self):
        vis = self.home / 'visualizations' / '2026' / '12' / '02' / str(uuid.uuid4())
        self.record(self.worktree, {'type': 'managed', 'file_system': {'type': 'restricted', 'entries': [
            {'path': {'type': 'path', 'path': str(self.worktree)}, 'access': 'write'},
            {'path': {'type': 'path', 'path': str(vis)}, 'access': 'write'},
        ]}})
        with self.assertRaises(BridgeError):
            self.verify(self.home, self.sid, self.worktree)


class CodexLookupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=SOURCE.parents[1] / '.ai-loop')
        self.addCleanup(self.temp.cleanup)
        self.npm_dir = Path(self.temp.name) / 'npm'
        self.npm_dir.mkdir()
        self.cmd = self.npm_dir / 'codex.cmd'
        self.cmd.write_text('@echo off\n', encoding='utf-8')

    def test_npm_vendor_native_codex_is_resolved_when_only_cmd_wrapper_is_on_path(self):
        import core
        native = (self.npm_dir / 'node_modules' / '@openai' / 'codex' / 'node_modules' / '@openai' /
                  'codex-win32-x64' / 'vendor' / 'x86_64-pc-windows-msvc' / 'bin' / 'codex.exe')
        native.parent.mkdir(parents=True)
        native.write_bytes(b'')
        which = lambda name: str(self.cmd) if name in ('codex.cmd', 'codex') else None
        with mock.patch('core.os.name', 'nt'), \
             mock.patch('core.platform.machine', return_value='AMD64'), \
             mock.patch('core.shutil.which', side_effect=which):
            self.assertEqual(core.find_native_codex(), str(native.resolve()))

    def test_cmd_wrapper_without_native_codex_is_rejected(self):
        import core
        which = lambda name: str(self.cmd) if name in ('codex.cmd', 'codex') else None
        with mock.patch('core.os.name', 'nt'), \
             mock.patch.dict(os.environ, {'APPDATA': str(self.temp.name)}, clear=False), \
             mock.patch('core.shutil.which', side_effect=which):
            with self.assertRaises(BridgeError):
                core.find_native_codex()


class LifecycleAndObservabilityTests(unittest.TestCase):
    def setUp(self):
        temp_root = SOURCE.parents[1] / '.ai-loop' / 'selftests'
        temp_root.mkdir(parents=True, exist_ok=True)
        self.temp_dir = Path(tempfile.mkdtemp(prefix='中文 生命周期-', dir=temp_root))
        self.addCleanup(cleanup_dir, self.temp_dir)
        self.repo = self.temp_dir / '主仓库'
        self.repo.mkdir()
        raw_git(self.repo, 'init', '-b', 'main')
        raw_git(self.repo, 'config', 'user.name', 'Bridge Test')
        raw_git(self.repo, 'config', 'user.email', 'bridge-test@example.invalid')
        (self.repo / '.gitignore').write_text('.ai-loop/\n__pycache__/\n', encoding='utf-8')
        (self.repo / 'src').mkdir()
        (self.repo / 'src' / 'app.py').write_text('VALUE = 1\n', encoding='utf-8')
        (self.repo / 'tools' / 'ai_loop' / 'templates').mkdir(parents=True)
        (self.repo / 'tools' / 'ai_loop' / 'templates' / 'STATE.md').write_text('# Template state\n', encoding='utf-8')
        self.policy = {
            'tests': {'pass': {'argv': ['{python}', '-c', 'print("ok")'], 'timeout_seconds': 10}},
            'task_timeout_seconds': 120,
            'log_tail_bytes': 4096,
        }
        (self.repo / 'tools' / 'ai_loop' / 'policy.json').write_text(json.dumps(self.policy), encoding='utf-8')
        raw_git(self.repo, 'add', '.')
        raw_git(self.repo, 'commit', '-m', 'baseline')
        self.bridge = Bridge(self.repo)
        self.worktree = Path(self.bridge.create_worktree('slot')['worktree'])
        self.session = str(uuid.uuid4())
        self.queue = self.repo / '.ai-loop' / 'fake_queue.py'
        self.queue.write_text(
            'import sys\n'
            'print("Warning: message was queued, but could not resume thread 0000: start a local daemon")\n',
            encoding='utf-8',
        )
        self.bridge.bind(str(self.worktree), self.session, check_session=False,
                         queue_argv=[sys.executable, str(self.queue)])
        self.addCleanup(self.wait_workers)

    def wait_workers(self):
        for child in self.bridge._children:
            child.wait(timeout=15)

    def dispatch_smoke(self, task_id='obs-smoke'):
        task_path = self.repo / '.ai-loop' / f'{task_id}.md'
        meta = {'task_id': task_id, 'mode': 'smoke', 'allow_paths': [], 'deny_paths': [],
                'test_ids': ['pass'], 'skills': []}
        task_path.write_text('```json\n' + json.dumps(meta) + '\n```\n\nSmoke.\n', encoding='utf-8')
        run = self.bridge.dispatch(str(task_path), 1, self.session)['run_id']
        end = time.monotonic() + 12
        while time.monotonic() < end:
            state = self.bridge.poll(run)
            if state['phase'] in {'WAITING', 'HALTED'}:
                return state
            time.sleep(.05)
        self.fail('Timed out waiting for WAITING')

    def test_done_accepts_uppercase_sha256_and_rejects_malformed_hex(self):
        waiting = self.dispatch_smoke('upper-hash')
        state = self.bridge.get_run(waiting['run_id'])
        out = Path(state['output_dir'])
        result = out / 'round-1-result.md'
        result.write_text('完成。\n', encoding='utf-8')
        upper_result = hashlib.sha256(result.read_bytes()).hexdigest().upper()
        data = {
            'run_id': state['run_id'],
            'round': 1,
            'session_id': state['session_id'],
            'worktree': str(self.worktree),
            'task_sha256': state['task_sha256'].upper(),
            'result_sha256': upper_result,
        }
        atomic_json(out / 'round-1.done', data)
        self.assertTrue(self.bridge.validate_done(state))
        for bad in ('Z' * 64, 'abc', 12345):
            atomic_json(out / 'round-1.done', {**data, 'result_sha256': bad})
            with self.assertRaises(BridgeError):
                self.bridge.validate_done(state)

    def test_public_exposes_delivery_note_waiting_hint_and_timing(self):
        waiting = self.dispatch_smoke('obs-note')
        self.assertIn('could not resume thread', waiting.get('delivery_note', ''))
        self.assertTrue(waiting.get('waiting_hint'))
        self.assertIsInstance(waiting.get('elapsed_seconds'), (int, float))
        self.assertIsInstance(waiting.get('remaining_seconds'), (int, float))
        state = self.bridge.get_run(waiting['run_id'])
        state['deadline'] = time.time() - 1
        self.bridge.save_run(state)
        end = time.monotonic() + 12
        halted = self.bridge.poll(waiting['run_id'])
        while halted['phase'] != 'HALTED' and time.monotonic() < end:
            time.sleep(.05)
            halted = self.bridge.poll(waiting['run_id'])
        self.assertEqual(halted['phase'], 'HALTED')
        self.assertIn('Desktop timeout', halted['reason'])
        self.assertIn('resume', halted['reason'].lower())

    def test_clean_worktree_removes_orphan_branch_and_allows_recreate(self):
        raw_git(self.repo, 'worktree', 'remove', str(self.worktree))
        with self.assertRaises(BridgeError) as ctx:
            self.bridge.create_worktree('slot')
        self.assertIn('worktree-clean', str(ctx.exception))
        cleaned = self.bridge.clean_worktree('slot')
        self.assertTrue(cleaned['cleaned'])
        self.assertTrue(cleaned['deleted_branch'])
        self.assertIsNone(self.bridge.status()['binding'])
        recreated = self.bridge.create_worktree('slot')
        self.assertTrue(Path(recreated['worktree']).is_dir())

    def test_clean_and_reset_refuse_dirty_or_unmerged_or_active_worktree(self):
        (self.worktree / 'src' / 'app.py').write_text('VALUE = 2\n', encoding='utf-8')
        with self.assertRaises(BridgeError):
            self.bridge.reset_worktree('slot')
        with self.assertRaises(BridgeError):
            self.bridge.clean_worktree('slot')
        raw_git(self.worktree, 'checkout', '--', 'src/app.py')
        raw_git(self.worktree, 'commit', '--allow-empty', '-m', 'unmerged work')
        with self.assertRaises(BridgeError):
            self.bridge.reset_worktree('slot')
        with self.assertRaises(BridgeError):
            self.bridge.clean_worktree('slot')
        raw_git(self.worktree, 'reset', '--hard', raw_git(self.repo, 'rev-parse', 'HEAD'))
        (self.repo / 'src' / 'app.py').write_text('VALUE = 9\n', encoding='utf-8')
        raw_git(self.repo, 'add', 'src/app.py')
        raw_git(self.repo, 'commit', '-m', 'advance main')
        reset_info = self.bridge.reset_worktree('slot')
        self.assertTrue(reset_info['reset'])
        self.assertEqual(raw_git(self.worktree, 'rev-parse', 'HEAD'), raw_git(self.repo, 'rev-parse', 'HEAD'))
        self.assertIsNone(self.bridge.status()['binding'])
        self.bridge.bind(str(self.worktree), self.session, check_session=False,
                         queue_argv=[sys.executable, str(self.queue)])
        waiting = self.dispatch_smoke('active-block')
        self.assertEqual(waiting['phase'], 'WAITING')
        with self.assertRaises(BridgeError):
            self.bridge.reset_worktree('slot')
        with self.assertRaises(BridgeError):
            self.bridge.clean_worktree('slot')

    def test_cli_worktree_reset_and_clean_commands(self):
        req = self.repo / '.ai-loop' / 'wt-op.json'
        req.write_text(json.dumps({'name': 'slot'}), encoding='utf-8')
        script = SOURCE / 'bridge.py'
        reset_res = subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(script), '--repo', str(self.repo),
             '--call', 'worktree-reset', '--request', str(req)],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(reset_res.returncode, 0, reset_res.stderr)
        self.assertTrue(json.loads(reset_res.stdout)['reset'])
        clean_res = subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(script), '--repo', str(self.repo),
             '--call', 'worktree-clean', '--request', str(req)],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(clean_res.returncode, 0, clean_res.stderr)
        self.assertTrue(json.loads(clean_res.stdout)['cleaned'])

    def test_handoff_and_rebind_preserve_dirty_worktree_and_enforce_boundaries(self):
        waiting = self.dispatch_smoke('part-1') if False else None
        task1 = self.repo / '.ai-loop' / 'part-1.md'
        task1.write_text('```json\n' + json.dumps({
            'task_id': 'part-1', 'mode': 'code', 'allow_paths': ['src/'],
            'deny_paths': [], 'test_ids': ['pass'], 'skills': [],
        }) + '\n```\n\nPart 1.\n', encoding='utf-8')
        run1 = self.bridge.dispatch(str(task1), 1, self.session)['run_id']
        end = time.monotonic() + 12
        while time.monotonic() < end and self.bridge.poll(run1)['phase'] != 'WAITING':
            time.sleep(.05)
        (self.worktree / 'src' / 'app.py').write_text('VALUE = 10\n', encoding='utf-8')
        info = self.bridge.handoff('Long context reached')
        self.assertTrue(info['handoff'])
        self.assertEqual(self.bridge.get_run(run1)['phase'], 'HANDOFF')
        self.assertTrue(self.bridge.status()['paused'])
        self.assertIsNone(self.bridge.status()['active'])
        new_session = str(uuid.uuid4())
        with self.assertRaises(BridgeError):
            self.bridge.bind(str(self.worktree), new_session, check_session=False,
                             queue_argv=[sys.executable, str(self.queue)])
        bound = self.bridge.bind(str(self.worktree), new_session, handoff=True, check_session=False,
                                 queue_argv=[sys.executable, str(self.queue)])
        self.assertTrue(bound['bound'])
        self.bridge.resume()
        task2 = self.repo / '.ai-loop' / 'part-2.md'
        task2.write_text('```json\n' + json.dumps({
            'task_id': 'part-2', 'mode': 'code', 'allow_paths': ['src/'],
            'deny_paths': [], 'test_ids': ['pass'], 'skills': [],
        }) + '\n```\n\nPart 2 continuation.\n', encoding='utf-8')
        run2 = self.bridge.dispatch(str(task2), 1, new_session)['run_id']
        end = time.monotonic() + 12
        while time.monotonic() < end and self.bridge.poll(run2)['phase'] != 'WAITING':
            time.sleep(.05)
        (self.worktree / 'src' / 'app.py').write_text('VALUE = 20\n', encoding='utf-8')
        s2 = self.bridge.get_run(run2)
        out2 = Path(s2['output_dir'])
        res2 = out2 / 'round-1-result.md'
        res2.write_text('续接完成。\n', encoding='utf-8')
        atomic_json(out2 / 'round-1.done', {
            'run_id': run2, 'round': 1, 'session_id': new_session,
            'worktree': str(self.worktree), 'task_sha256': s2['task_sha256'],
            'result_sha256': hashlib.sha256(res2.read_bytes()).hexdigest(),
        })
        self.bridge.verify_and_report(run2)
        end = time.monotonic() + 12
        while time.monotonic() < end:
            done = self.bridge.poll(run2)
            if done['phase'] in {'PASSED', 'HALTED', 'FAILED'}:
                break
            time.sleep(.05)
        self.assertEqual(done['phase'], 'PASSED', done)

    def test_handoff_refuses_and_halts_on_boundary_violation(self):
        task1 = self.repo / '.ai-loop' / 'bad-part.md'
        task1.write_text('```json\n' + json.dumps({
            'task_id': 'bad-part', 'mode': 'code', 'allow_paths': ['src/'],
            'deny_paths': [], 'test_ids': ['pass'], 'skills': [],
        }) + '\n```\n\nBad part.\n', encoding='utf-8')
        run1 = self.bridge.dispatch(str(task1), 1, self.session)['run_id']
        end = time.monotonic() + 12
        while time.monotonic() < end and self.bridge.poll(run1)['phase'] != 'WAITING':
            time.sleep(.05)
        (self.worktree / 'outside.txt').write_text('forbidden', encoding='utf-8')
        with self.assertRaises(BridgeError):
            self.bridge.handoff('Try handoff with violation')
        self.assertEqual(self.bridge.get_run(run1)['phase'], 'HALTED')
        self.assertTrue(self.bridge.status()['halted'])

    def test_cli_handoff_and_rebind_commands(self):
        task1 = self.repo / '.ai-loop' / 'cli-part.md'
        task1.write_text('```json\n' + json.dumps({
            'task_id': 'cli-part', 'mode': 'smoke', 'allow_paths': [],
            'deny_paths': [], 'test_ids': ['pass'], 'skills': [],
        }) + '\n```\n\nCLI handoff.\n', encoding='utf-8')
        run1 = self.bridge.dispatch(str(task1), 1, self.session)['run_id']
        end = time.monotonic() + 12
        while time.monotonic() < end and self.bridge.poll(run1)['phase'] != 'WAITING':
            time.sleep(.05)
        script = SOURCE / 'bridge.py'
        req = self.repo / '.ai-loop' / 'handoff.json'
        req.write_text(json.dumps({'reason': 'Manual context pause'}), encoding='utf-8')
        res = subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(script), '--repo', str(self.repo),
             '--call', 'handoff', '--request', str(req)],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(json.loads(res.stdout)['handoff'])


class SyncTests(unittest.TestCase):
    def setUp(self):
        temp_root = SOURCE.parents[1] / '.ai-loop' / 'selftests'
        temp_root.mkdir(parents=True, exist_ok=True)
        self.temp_dir = Path(tempfile.mkdtemp(prefix='sync-', dir=temp_root))
        self.addCleanup(cleanup_dir, self.temp_dir)
        self.src = self.temp_dir / 'control'
        self.dst = self.temp_dir / 'target-project'
        self.global_skills = self.temp_dir / 'global-skills'
        (self.src / 'tools' / 'ai_loop' / 'templates').mkdir(parents=True)
        (self.src / 'tools' / 'ai_loop' / 'tests').mkdir(parents=True)
        (self.src / '.agents' / 'workflows').mkdir(parents=True)
        (self.src / '.agents' / 'skills' / 'ai-loop-controller').mkdir(parents=True)
        for rel, body in (
            ('tools/ai_loop/bridge.py', 'BRIDGE_V2\n'),
            ('tools/ai_loop/core.py', 'CORE_V2\n'),
            ('tools/ai_loop/worker.py', 'WORKER_V2\n'),
            ('tools/ai_loop/sync.py', 'SYNC_V2\n'),
            ('tools/ai_loop/worktree.ps1', 'PS1_V2\n'),
            ('tools/ai_loop/templates/STATE.md', '# STATE\n'),
            ('tools/ai_loop/templates/task.md', '# TASK\n'),
            ('tools/ai_loop/tests/test_bridge.py', '# TESTS\n'),
            ('.agents/workflows/ai-loop.md', '# WORKFLOW\n'),
            ('.agents/skills/ai-loop-controller/SKILL.md', '# SKILL V2\n'),
            ('AGENTS.md', '# CONTROL AGENTS\n'),
            ('tools/ai_loop/policy.json', '{"tests": {}}\n'),
        ):
            (self.src / rel).write_text(body, encoding='utf-8')
        (self.dst / 'tools' / 'ai_loop').mkdir(parents=True)
        (self.dst / 'AGENTS.md').write_text('# PROJECT AGENTS\n', encoding='utf-8')
        (self.dst / 'tools' / 'ai_loop' / 'policy.json').write_text('{"tests": {"custom": {}}}\n', encoding='utf-8')
        (self.dst / 'tools' / 'ai_loop' / 'core.py').write_text('CORE_V1\n', encoding='utf-8')

    def test_sync_check_and_apply_preserves_project_files_and_syncs_global_skill(self):
        import sync
        report = sync.sync_targets(self.src, target_repos=[self.dst], global_skill_dir=self.global_skills, apply=False)
        self.assertFalse(report['in_sync'])
        self.assertEqual((self.dst / 'tools' / 'ai_loop' / 'core.py').read_text(encoding='utf-8'), 'CORE_V1\n')
        applied = sync.sync_targets(self.src, target_repos=[self.dst], global_skill_dir=self.global_skills, apply=True)
        self.assertTrue(applied['in_sync'])
        self.assertEqual((self.dst / 'tools' / 'ai_loop' / 'core.py').read_text(encoding='utf-8'), 'CORE_V2\n')
        self.assertEqual((self.dst / 'AGENTS.md').read_text(encoding='utf-8'), '# PROJECT AGENTS\n')
        self.assertEqual((self.dst / 'tools' / 'ai_loop' / 'policy.json').read_text(encoding='utf-8'),
                         '{"tests": {"custom": {}}}\n')
        self.assertEqual((self.global_skills / 'ai-loop-controller' / 'SKILL.md').read_text(encoding='utf-8'),
                         '# SKILL V2\n')
        after = sync.sync_targets(self.src, target_repos=[self.dst],
                                  global_skill_dir=self.global_skills / 'ai-loop-controller', apply=False)
        self.assertTrue(after['in_sync'])

    def test_sync_cli_check_exit_codes_and_apply(self):
        script = SOURCE / 'sync.py'
        drift = subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(script), '--source', str(self.src),
             '--target-repo', str(self.dst), '--global-skill-dir', str(self.global_skills), '--json'],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(drift.returncode, 2, drift.stderr)
        self.assertFalse(json.loads(drift.stdout)['in_sync'])
        applied = subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(script), '--source', str(self.src),
             '--target-repo', str(self.dst), '--global-skill-dir', str(self.global_skills), '--apply', '--json'],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertTrue(json.loads(applied.stdout)['in_sync'])


class ZeroCommandWorkflowTests(unittest.TestCase):
    def setUp(self):
        temp_root = SOURCE.parents[1] / '.ai-loop' / 'selftests'
        temp_root.mkdir(parents=True, exist_ok=True)
        self.temp_dir = Path(tempfile.mkdtemp(prefix='zero-cmd-', dir=temp_root))
        self.addCleanup(cleanup_dir, self.temp_dir)
        self.repo = self.temp_dir / '主仓库'
        self.repo.mkdir()
        raw_git(self.repo, 'init', '-b', 'main')
        raw_git(self.repo, 'config', 'user.name', 'Bridge Test')
        raw_git(self.repo, 'config', 'user.email', 'bridge-test@example.invalid')
        (self.repo / '.gitignore').write_text('.ai-loop/\n__pycache__/\n*.py[cod]\n', encoding='utf-8')
        (self.repo / 'src').mkdir()
        (self.repo / 'src' / 'app.py').write_text('VALUE = 1\n', encoding='utf-8')
        (self.repo / 'tools' / 'ai_loop' / 'templates').mkdir(parents=True)
        (self.repo / 'tools' / 'ai_loop' / 'templates' / 'STATE.md').write_text('# Template state\n', encoding='utf-8')
        self.policy = {
            'tests': {'pass': {'argv': ['{python}', '-c', 'print("ok")'], 'timeout_seconds': 10}},
            'task_timeout_seconds': 120,
            'log_tail_bytes': 4096,
        }
        self.policy_file = self.repo / 'tools' / 'ai_loop' / 'policy.json'
        self.policy_file.write_text(json.dumps(self.policy), encoding='utf-8')
        raw_git(self.repo, 'add', '.')
        raw_git(self.repo, 'commit', '-m', 'baseline')
        self.bridge = Bridge(self.repo)
        self.queue = self.repo / '.ai-loop' / 'fake_queue.py'
        self.queue.write_text('import sys\nprint("queued fixture")\n', encoding='utf-8')
        self.codex_home = self.temp_dir / 'codex-home'
        self.codex_home.mkdir()
        self.addCleanup(self.wait_workers)

    def wait_workers(self):
        for child in self.bridge._children:
            child.wait(timeout=15)

    def wait_phase(self, run_id, phases, timeout=12):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            state = self.bridge.poll(run_id)
            if state['phase'] in phases:
                return state
            time.sleep(.05)
        self.fail(f'Timed out waiting for {phases}: {self.bridge.poll(run_id)}')

    def make_task(self, task_id='zc-task', mode='code', allowed=None, test_ids=None):
        path = self.repo / '.ai-loop' / f'{task_id}.md'
        meta = {'task_id': task_id, 'mode': mode,
                'allow_paths': allowed if allowed is not None else ['src/'],
                'deny_paths': [], 'test_ids': test_ids or ['pass'], 'skills': []}
        path.write_text('```json\n' + json.dumps(meta) + '\n```\n\nTask.\n', encoding='utf-8')
        return str(path)

    def write_done(self, run_id, worktree, summary='完成。\n'):
        state = self.bridge.get_run(run_id)
        out = Path(state['output_dir'])
        result = out / f"round-{state['round']}-result.md"
        result.write_text(summary, encoding='utf-8')
        atomic_json(out / f"round-{state['round']}.done", {
            'run_id': run_id, 'round': state['round'], 'session_id': state['session_id'],
            'worktree': str(worktree), 'task_sha256': state['task_sha256'],
            'result_sha256': hashlib.sha256(result.read_bytes()).hexdigest(),
        })

    def test_normalize_session_id_accepts_uuid_and_codex_thread_uri_and_rejects_invalid(self):
        import core
        raw_id = str(uuid.uuid4())
        upper = raw_id.upper()
        self.assertEqual(core.normalize_session_id(raw_id), raw_id)
        self.assertEqual(core.normalize_session_id(f'  {upper}  '), raw_id)
        self.assertEqual(core.normalize_session_id(f'codex://threads/{upper}'), raw_id)
        self.assertEqual(core.normalize_session_id(f'  CODEX://THREADS/{upper}/?foo=bar#baz  '), raw_id)
        for bad in ('', 'not-a-uuid', f'https://example.com/threads/{raw_id}', 12345, None):
            with self.assertRaises(BridgeError):
                core.normalize_session_id(bad)

    def test_ensure_worktree_is_idempotent_and_rejects_invalid_name(self):
        first = self.bridge.ensure_worktree()
        self.assertTrue(first['created'])
        self.assertFalse(first['reused'])
        wt = Path(first['worktree'])
        self.assertEqual(wt.name, 'work')
        state_file = wt / '.ai-loop' / 'STATE.md'
        self.assertTrue(state_file.is_file())
        state_file.unlink()
        second = self.bridge.ensure_worktree('work')
        self.assertFalse(second['created'])
        self.assertTrue(second['reused'])
        self.assertEqual(second['worktree'], first['worktree'])
        self.assertTrue(state_file.is_file())
        with self.assertRaises(BridgeError):
            self.bridge.ensure_worktree('../bad')
        orphan_wt = Path(self.bridge.create_worktree('orphan')['worktree'])
        raw_git(self.repo, 'worktree', 'remove', str(orphan_wt))
        with self.assertRaises(BridgeError):
            self.bridge.ensure_worktree('orphan')

    def test_bind_session_parses_uri_enforces_session_verification_and_supports_handoff_resume(self):
        wt = Path(self.bridge.ensure_worktree('work')['worktree'])
        sid = str(uuid.uuid4())
        (self.codex_home / 'session_index.jsonl').write_text(json.dumps({'id': sid}) + '\n', encoding='utf-8')
        fake_codex = str(self.temp_dir / 'codex.exe')
        with mock.patch.dict(os.environ, {'CODEX_HOME': str(self.codex_home)}, clear=False), \
             mock.patch('core.find_native_codex', return_value=fake_codex), \
             mock.patch('core.verify_session_metadata',
                        return_value={'cwd': str(wt), 'sandbox_type': 'workspace-write'}) as verify_mock:
            bound = self.bridge.bind_session(f'codex://threads/{sid.upper()}/')
            self.assertTrue(bound['bound'])
            self.assertFalse(bound['resumed'])
            self.assertEqual(bound['session_id'], sid)
            verify_mock.assert_called_once()
        # Dirty handoff + resume
        (wt / 'src' / 'app.py').write_text('VALUE = 2\n', encoding='utf-8')
        self.bridge.handoff_session('Long context')
        sid2 = str(uuid.uuid4())
        (self.codex_home / 'session_index.jsonl').write_text(
            json.dumps({'id': sid}) + '\n' + json.dumps({'id': sid2}) + '\n', encoding='utf-8'
        )
        with mock.patch.dict(os.environ, {'CODEX_HOME': str(self.codex_home)}, clear=False), \
             mock.patch('core.find_native_codex', return_value=fake_codex), \
             mock.patch('core.verify_session_metadata',
                        return_value={'cwd': str(wt), 'sandbox_type': 'workspace-write'}):
            rebound = self.bridge.bind_session(f'codex://threads/{sid2}', handoff=True, resume=True)
            self.assertTrue(rebound['bound'])
            self.assertTrue(rebound['resumed'])
            self.assertEqual(rebound['session_id'], sid2)
            self.assertFalse(self.bridge.status()['paused'])
        # Halted blocks bind_session
        board = self.bridge.board()
        board['halted'] = True
        atomic_json(self.bridge.board_path, board)
        with mock.patch.dict(os.environ, {'CODEX_HOME': str(self.codex_home)}, clear=False), \
             mock.patch('core.find_native_codex', return_value=fake_codex), \
             mock.patch('core.verify_session_metadata',
                        return_value={'cwd': str(wt), 'sandbox_type': 'workspace-write'}):
            with self.assertRaises(BridgeError):
                self.bridge.bind_session(sid2, handoff=True, resume=True)

    def test_handoff_session_archives_round_and_halts_on_violation(self):
        wt = Path(self.bridge.ensure_worktree('work')['worktree'])
        sid = str(uuid.uuid4())
        self.bridge.bind(str(wt), sid, check_session=False, queue_argv=[sys.executable, str(self.queue)])
        run1 = self.bridge.dispatch(self.make_task('ho-1', mode='code'), 1, sid)['run_id']
        self.wait_phase(run1, {'WAITING'})
        (wt / 'src' / 'app.py').write_text('VALUE = 5\n', encoding='utf-8')
        res = self.bridge.handoff_session('Switch session')
        self.assertTrue(res['handoff'])
        self.assertEqual(res['handoff_template'], 'tools/ai_loop/templates/handoff.md')
        self.assertEqual(self.bridge.get_run(run1)['phase'], 'HANDOFF')
        # Rebind and test violation path
        sid2 = str(uuid.uuid4())
        self.bridge.bind(str(wt), sid2, handoff=True, check_session=False,
                         queue_argv=[sys.executable, str(self.queue)])
        self.bridge.resume()
        run2 = self.bridge.dispatch(self.make_task('ho-2', mode='code'), 1, sid2)['run_id']
        self.wait_phase(run2, {'WAITING'})
        (wt / 'forbidden.txt').write_text('bad', encoding='utf-8')
        with self.assertRaises(BridgeError):
            self.bridge.handoff_session('Should halt')
        self.assertEqual(self.bridge.get_run(run2)['phase'], 'HALTED')
        self.assertTrue(self.bridge.status()['halted'])

    def test_integrate_approved_cherry_picks_resets_worktree_and_preserves_binding(self):
        wt = Path(self.bridge.ensure_worktree('work')['worktree'])
        sid = str(uuid.uuid4())
        self.bridge.bind(str(wt), sid, check_session=False, queue_argv=[sys.executable, str(self.queue)])
        run = self.bridge.dispatch(self.make_task('int-1', mode='code'), 1, sid)['run_id']
        self.wait_phase(run, {'WAITING'})
        (wt / 'src' / 'app.py').write_text('VALUE = 42\n', encoding='utf-8')
        (wt / 'src' / 'new_mod.py').write_text('CREATED = True\n', encoding='utf-8')
        self.write_done(run, wt)
        self.bridge.verify_and_report(run)
        self.assertEqual(self.wait_phase(run, {'PASSED', 'HALTED', 'FAILED'})['phase'], 'PASSED')
        self.bridge.review(run, 'approve', 'Looks good')

        # confirm=False must be rejected
        with self.assertRaises(BridgeError):
            self.bridge.integrate_approved(run, confirm=False)

        # Dirty main must be rejected
        (self.repo / 'dirty.txt').write_text('temp', encoding='utf-8')
        with self.assertRaises(BridgeError):
            self.bridge.integrate_approved(run, confirm=True)
        (self.repo / 'dirty.txt').unlink()

        old_head = raw_git(self.repo, 'rev-parse', 'HEAD')
        integrated = self.bridge.integrate_approved(run, confirm=True)
        self.assertTrue(integrated['integrated'])
        self.assertFalse(integrated['already_integrated'])
        self.assertFalse(integrated['pushed'])
        self.assertTrue(integrated['worktree_reset'])
        self.assertTrue(integrated['binding_preserved'])
        new_head = raw_git(self.repo, 'rev-parse', 'HEAD')
        self.assertNotEqual(new_head, old_head)
        self.assertEqual((self.repo / 'src' / 'app.py').read_text(encoding='utf-8'), 'VALUE = 42\n')
        self.assertEqual((self.repo / 'src' / 'new_mod.py').read_text(encoding='utf-8'), 'CREATED = True\n')
        self.assertEqual(raw_git(wt, 'rev-parse', 'HEAD'), new_head)
        self.assertEqual(raw_git(wt, 'status', '--porcelain', '--untracked-files=all'), '')
        self.assertTrue((wt / '.ai-loop' / 'STATE.md').is_file())
        self.assertIsNotNone(self.bridge.status()['binding'])

        # Idempotent repeat
        repeat = self.bridge.integrate_approved(run, confirm=True)
        self.assertTrue(repeat['already_integrated'])
        self.assertEqual(repeat['commit'], new_head)

        # Can dispatch next task immediately with preserved binding
        run_next = self.bridge.dispatch(self.make_task('int-smoke', mode='smoke', allowed=[]), 1, sid)['run_id']
        self.wait_phase(run_next, {'WAITING'})
        self.write_done(run_next, wt)
        self.bridge.verify_and_report(run_next)
        self.assertEqual(self.wait_phase(run_next, {'PASSED', 'HALTED', 'FAILED'})['phase'], 'PASSED')
        self.bridge.review(run_next, 'approve', 'Smoke ok')
        with self.assertRaises(BridgeError):
            self.bridge.integrate_approved(run_next, confirm=True)

        # Conflict test aborts cleanly
        run_conf = self.bridge.dispatch(self.make_task('int-conf', mode='code'), 1, sid)['run_id']
        self.wait_phase(run_conf, {'WAITING'})
        (wt / 'src' / 'app.py').write_text('VALUE = 100\n', encoding='utf-8')
        self.write_done(run_conf, wt)
        self.bridge.verify_and_report(run_conf)
        self.assertEqual(self.wait_phase(run_conf, {'PASSED', 'HALTED', 'FAILED'})['phase'], 'PASSED')
        self.bridge.review(run_conf, 'approve', 'Conflict candidate')
        (self.repo / 'src' / 'app.py').write_text('VALUE = 999\n', encoding='utf-8')
        raw_git(self.repo, 'add', 'src/app.py')
        raw_git(self.repo, 'commit', '-m', 'main diverges')
        with self.assertRaises(BridgeError):
            self.bridge.integrate_approved(run_conf, confirm=True)
        self.assertFalse((self.repo / '.git' / 'CHERRY_PICK_HEAD').exists())
        self.assertEqual(raw_git(self.repo, 'status', '--porcelain', '--untracked-files=all'), '')

    def test_status_reports_stale_code_and_chinese_summary(self):
        unbound = self.bridge.status()
        self.assertFalse(unbound['stale_code'])
        self.assertEqual(unbound['stale_files'], [])
        self.assertIn('未绑定', unbound['summary_zh'])
        self.assertTrue(unbound['next_action_zh'])

        wt = Path(self.bridge.ensure_worktree('work')['worktree'])
        sid = str(uuid.uuid4())
        self.bridge.bind(str(wt), sid, check_session=False, queue_argv=[sys.executable, str(self.queue)])
        idle = self.bridge.status()
        self.assertIn('空闲', idle['summary_zh'])

        self.bridge.pause()
        paused = self.bridge.status()
        self.assertIn('暂停', paused['summary_zh'])

        board = self.bridge.board()
        board['halted'] = True
        atomic_json(self.bridge.board_path, board)
        halted = self.bridge.status()
        self.assertIn('熔断', halted['summary_zh'])

        # Modify policy.json to trigger stale_code
        updated_policy = dict(self.policy, task_timeout_seconds=180)
        self.policy_file.write_text(json.dumps(updated_policy), encoding='utf-8')
        stale = self.bridge.status()
        self.assertTrue(stale['stale_code'])
        self.assertIn('policy.json', stale['stale_files'])
        self.assertIn('刷新 MCP', stale['summary_zh'])

    def test_notifications_trigger_on_ready_and_terminal_when_enabled_and_stay_silent_by_default(self):
        wt = Path(self.bridge.ensure_worktree('work')['worktree'])
        sid = str(uuid.uuid4())
        self.bridge.bind(str(wt), sid, check_session=False, queue_argv=[sys.executable, str(self.queue)])
        with mock.patch('core._send_windows_notification') as notify_mock:
            run = self.bridge.dispatch(self.make_task('ntf-off', mode='smoke', allowed=[]), 1, sid)['run_id']
            self.wait_phase(run, {'WAITING'})
            self.write_done(run, wt)
            self.wait_phase(run, {'READY'})
            self.bridge.verify_and_report(run)
            self.wait_phase(run, {'PASSED', 'HALTED', 'FAILED'})
            notify_mock.assert_not_called()
        self.bridge.review(run, 'approve', 'finish silent run')

        self.policy['notifications'] = {'enabled': True, 'sound': True, 'toast': True}
        self.policy_file.write_text(json.dumps(self.policy), encoding='utf-8')
        with mock.patch('core._send_windows_notification', side_effect=RuntimeError('toast fail')) as notify_mock:
            run2 = self.bridge.dispatch(self.make_task('ntf-on', mode='smoke', allowed=[]), 1, sid)['run_id']
            self.wait_phase(run2, {'WAITING'})
            self.write_done(run2, wt)
            self.assertEqual(self.wait_phase(run2, {'READY'})['phase'], 'READY')
            self.assertGreaterEqual(notify_mock.call_count, 1)
            self.bridge.verify_and_report(run2)
            # Worker runs in child process so finalize runs there; test direct finalize notification too.
            self.assertEqual(self.wait_phase(run2, {'PASSED', 'HALTED', 'FAILED'})['phase'], 'PASSED')
            state2 = self.bridge.get_run(run2)
            state2['worker_token'] = 'notify-direct-token'
            self.bridge.save_run(state2)
            calls_before = notify_mock.call_count
            self.bridge.finalize(state2, 'PASSED', 'direct notify check', [], [], '')
            self.assertEqual(notify_mock.call_count, calls_before + 1)

    def test_stdio_mcp_exposes_boolean_arguments_for_new_tools(self):
        script = SOURCE / 'bridge.py'
        with tempfile.TemporaryDirectory(dir=SOURCE.parents[1] / '.ai-loop') as temp:
            reqs = [
                {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                 'params': {'name': 'integrate_approved', 'arguments': {'run_id': str(uuid.uuid4()), 'confirm': 'true'}}},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                 'params': {'name': 'bind_session', 'arguments': {'session_id': str(uuid.uuid4()), 'handoff': 'yes'}}},
            ]
            res = subprocess.run(
                [sys.executable, '-X', 'utf8', '-B', str(script), '--repo', temp, '--stdio'],
                input=''.join(json.dumps(r) + '\n' for r in reqs),
                text=True, encoding='utf-8', capture_output=True, timeout=10,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            replies = [json.loads(line) for line in res.stdout.splitlines()]
            self.assertTrue(replies[0]['result']['isError'])
            self.assertIn('confirm', replies[0]['result']['content'][0]['text'])
            self.assertTrue(replies[1]['result']['isError'])
            self.assertIn('handoff', replies[1]['result']['content'][0]['text'])


class SyncInitTests(unittest.TestCase):
    def setUp(self):
        temp_root = SOURCE.parents[1] / '.ai-loop' / 'selftests'
        temp_root.mkdir(parents=True, exist_ok=True)
        self.temp_dir = Path(tempfile.mkdtemp(prefix='sync-init-', dir=temp_root))
        self.addCleanup(cleanup_dir, self.temp_dir)
        self.src = self.temp_dir / 'control'
        self.fresh = self.temp_dir / 'fresh-project'
        self.existing = self.temp_dir / 'existing-project'
        self.fresh.mkdir()
        self.existing.mkdir()
        (self.src / 'tools' / 'ai_loop' / 'templates').mkdir(parents=True)
        (self.src / 'tools' / 'ai_loop' / 'tests').mkdir(parents=True)
        (self.src / '.agents' / 'workflows').mkdir(parents=True)
        (self.src / '.agents' / 'skills' / 'ai-loop-controller').mkdir(parents=True)
        for rel, body in (
            ('tools/ai_loop/bridge.py', 'BRIDGE\n'),
            ('tools/ai_loop/core.py', 'CORE\n'),
            ('tools/ai_loop/worker.py', 'WORKER\n'),
            ('tools/ai_loop/sync.py', 'SYNC\n'),
            ('tools/ai_loop/worktree.ps1', 'PS1\n'),
            ('tools/ai_loop/templates/STATE.md', '# STATE\n'),
            ('tools/ai_loop/templates/task.md', '# TASK\n'),
            ('tools/ai_loop/templates/handoff.md', '# HANDOFF\n'),
            ('tools/ai_loop/tests/test_bridge.py', '# TESTS\n'),
            ('.agents/workflows/ai-loop.md', '# WORKFLOW\n'),
            ('.agents/skills/ai-loop-controller/SKILL.md', '# SKILL\n'),
            ('AGENTS.md', '# DEFAULT AGENTS\n'),
            ('tools/ai_loop/policy.json', '{"tests": {"bridge-unit": {}}}\n'),
        ):
            (self.src / rel).write_text(body, encoding='utf-8')
        (self.existing / 'tools' / 'ai_loop').mkdir(parents=True)
        (self.existing / 'AGENTS.md').write_text('# CUSTOM AGENTS\n', encoding='utf-8')
        (self.existing / 'tools' / 'ai_loop' / 'policy.json').write_text('{"tests": {"mine": {}}}\n', encoding='utf-8')
        (self.existing / '.gitignore').write_text('dist/\n', encoding='utf-8')

    def test_sync_init_bootstraps_missing_project_files_gitignore_and_mcp_snippet_without_overwriting(self):
        script = SOURCE / 'sync.py'
        chk = subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(script), '--source', str(self.src),
             '--target-repo', str(self.fresh), '--init', '--json'],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(chk.returncode, 2, chk.stderr)
        chk_data = json.loads(chk.stdout)
        self.assertFalse(chk_data['in_sync'])
        self.assertFalse((self.fresh / 'AGENTS.md').exists())

        app = subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(script), '--source', str(self.src),
             '--target-repo', str(self.fresh), '--init', '--apply', '--json'],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(app.returncode, 0, app.stderr)
        app_data = json.loads(app.stdout)
        self.assertTrue(app_data['in_sync'])
        self.assertEqual((self.fresh / 'AGENTS.md').read_text(encoding='utf-8'), '# DEFAULT AGENTS\n')
        self.assertEqual((self.fresh / 'tools' / 'ai_loop' / 'templates' / 'handoff.md').read_text(encoding='utf-8'),
                         '# HANDOFF\n')
        self.assertTrue((self.fresh / 'tools' / 'ai_loop' / 'policy.json').is_file())
        gitignore = (self.fresh / '.gitignore').read_text(encoding='utf-8')
        for entry in ('.ai-loop/', '__pycache__/', '*.py[cod]'):
            self.assertIn(entry, gitignore)
        snippet = app_data['repos'][0]['mcp_config_snippet']
        server_cfg = next(iter(snippet['mcpServers'].values()))
        self.assertEqual(len(server_cfg['enabledTools']), 12)
        self.assertIn('integrate_approved', server_cfg['enabledTools'])

        # Existing repo keeps custom files and appends only missing gitignore entries
        app2 = subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(script), '--source', str(self.src),
             '--target-repo', str(self.existing), '--init', '--apply', '--json'],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(app2.returncode, 0, app2.stderr)
        self.assertEqual((self.existing / 'AGENTS.md').read_text(encoding='utf-8'), '# CUSTOM AGENTS\n')
        self.assertEqual((self.existing / 'tools' / 'ai_loop' / 'policy.json').read_text(encoding='utf-8'),
                         '{"tests": {"mine": {}}}\n')
        gi_existing = (self.existing / '.gitignore').read_text(encoding='utf-8')
        self.assertTrue(gi_existing.startswith('dist/\n'))
        self.assertIn('.ai-loop/', gi_existing)


class WorktreePs1Tests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows PowerShell 5.1 check')
    def test_worktree_ps1_parses_in_ps51_with_work_default_and_swap_recover_actions(self):
        ps1 = SOURCE / 'worktree.ps1'
        cmd = (
            "$errors=$null; "
            f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{ps1}', [ref]$null, [ref]$errors); "
            "if ($errors) { $errors | ForEach-Object { $_.ToString() }; exit 1 }; "
            "$text=[System.IO.File]::ReadAllText('" + str(ps1) + "', [System.Text.Encoding]::UTF8); "
            "Write-Output 'SYNTAX_OK'"
        )
        res = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', cmd],
                             capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn('SYNTAX_OK', res.stdout)
        content = ps1.read_text(encoding='utf-8')
        self.assertIn("[string]$Name = 'work'", content)
        self.assertIn("'swap'", content)
        self.assertIn("'recover'", content)
        self.assertIn('Resolve-CodexSessionId', content)


if __name__ == '__main__':
    unittest.main()
