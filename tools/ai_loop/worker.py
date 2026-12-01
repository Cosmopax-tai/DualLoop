"""Detached host work; never called as an arbitrary user-supplied command."""
import argparse
from pathlib import Path
import os
import sys
import traceback

from core import Bridge, BridgeError, atomic_json, digest, run_bounded, utf8_env, verify_session_metadata


def dispatch(bridge, state):
    with bridge.lock():
        board = bridge.board()
        if board['paused'] or board['halted']:
            raise BridgeError('Controller paused before delivery')
        binding = board['binding']
    if binding.get('verify_session'):
        verify_session_metadata(Path(binding['codex_home']), state['session_id'], state['worktree'])
    task = str(Path(state['output_dir']) / f"round-{state['round']}-task.md")
    message = f"执行已授权任务单：{task}。先阅读任务单，遵守文件范围和末尾完工协议；完成后写摘要及 .done，然后停止等待审查。"
    os.environ['CODEX_HOME'] = binding['codex_home']
    result = run_bounded([*binding['queue_argv'], 'queue', '--thread', state['session_id'],
                          '--message', message, '--resume'], bridge.repo, 30, 8192)
    if result['exit_code'] or result['timed_out']:
        raise BridgeError('Queue delivery failed or ambiguous: ' + result['tail'])
    with bridge.lock():
        current = bridge.get_run(state['run_id'])
        if current.get('worker_token') != state.get('worker_token') or current['phase'] != 'DISPATCHING':
            return
        current['phase'] = 'WAITING'
        current['delivery_note'] = result['tail']
        bridge.save_run(current)


def verify(bridge, state):
    if not bridge.validate_done(state):
        raise BridgeError('Missing completion signal')
    changes, violations = bridge.inspect_changes(state)
    if violations:
        bridge.finalize(state, 'HALTED', 'Boundary violation before host tests', changes, violations, 'Tests refused.\n')
        return
    if state['mode'] == 'code' and bridge.working_fingerprint(state) == state['dispatch_fingerprint']:
        bridge.finalize(state, 'HALTED', 'empty code change; human intervention required', changes, [], 'Tests not run.\n')
        return
    fingerprint = bridge.working_fingerprint(state)
    signal = Path(state['output_dir']) / f"round-{state['round']}.done"
    signal_hash = digest(signal)
    state['verified_fingerprint'] = fingerprint
    policy = bridge.policy()
    logs = []
    for test_id in state['test_ids']:
        with bridge.lock():
            board = bridge.board()
            if board['paused'] or board['halted']:
                bridge_reason = 'Paused before next host test; human intervention required'
                break
        before, violations = bridge.inspect_changes(state)
        if violations:
            bridge_reason = 'Boundary violation before host test'
            break
        spec = policy['tests'][test_id]
        substitutions = {'python': sys.executable, 'repo': state['worktree'], 'control': str(bridge.repo)}
        argv = [arg.format_map(substitutions) for arg in spec['argv']]
        if Path(argv[0]).resolve() == Path(sys.executable).resolve() and '-I' not in argv[1:]:
            argv.insert(1, '-I')
        result = run_bounded(argv, state['worktree'], spec.get('timeout_seconds', 300), policy.get('log_tail_bytes', 65536))
        state['tests'].append({'id': test_id, **result})
        logs.append(f"=== {test_id}: exit={result['exit_code']} timeout={result['timed_out']} ===\n{result['tail']}\n")
        changes, violations = bridge.inspect_changes(state)
        if bridge.working_fingerprint(state) != fingerprint:
            violations.append('Source changed while testing; evidence is stale')
        if digest(signal) != signal_hash or not bridge.validate_done(state):
            violations.append('Completion artifacts changed while testing')
        if violations:
            bridge_reason = 'Boundary violation after host test'
            break
        if result['exit_code'] or result['timed_out']:
            bridge_reason = 'Host test failed: ' + test_id
            break
    else:
        bridge_reason = 'All host tests passed; architect review required'
    passed = not violations and len(state['tests']) == len(state['test_ids']) and all(
        t['exit_code'] == 0 and not t['timed_out'] for t in state['tests'])
    phase = 'HALTED' if violations or bridge_reason.startswith('Paused') else ('PASSED' if passed else 'FAILED')
    bridge.finalize(state, phase, bridge_reason, changes, violations, ''.join(logs))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--operation', choices=['dispatch', 'verify', 'abort'], required=True)
    parser.add_argument('--token', required=True)
    args = parser.parse_args()
    bridge = Bridge(args.repo)
    state = bridge.get_run(args.run_id)
    if state.get('worker_token') != args.token:
        return
    try:
        if args.operation == 'abort':
            changes, violations = bridge.inspect_changes(state)
            bridge.finalize(state, 'HALTED', state['reason'], changes, violations + [state['reason']], 'Tests not run.\n')
        else:
            (dispatch if args.operation == 'dispatch' else verify)(bridge, state)
    except Exception as exc:
        traceback.print_exc()
        state = bridge.get_run(args.run_id)
        bridge.finalize(state, 'HALTED', 'Worker failure: ' + str(exc), [], [str(exc)], 'Worker failed; see worker log.\n')


if __name__ == '__main__':
    main()
