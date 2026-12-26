"""JSON-RPC MCP over stdio, plus explicit human-only setup commands."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

from core import Bridge, BridgeError, atomic_json, atomic_text, git, read_json


TOOLS = {
    'dispatch': ('投递受限任务并立即返回 run_id，不等待桌面执行。', {
        'task_path': {'type': 'string'}, 'round': {'type': 'integer', 'minimum': 1, 'maximum': 3},
        'session_id': {'type': 'string'}}, ['task_path', 'round', 'session_id']),
    'poll': ('立即查询状态。', {'run_id': {'type': 'string'}}, ['run_id']),
    'wait': ('短等待，最多 15 秒；不会等待整个编码过程。', {
        'run_id': {'type': 'string'}, 'seconds': {'type': 'number', 'minimum': 0, 'maximum': 15}}, ['run_id']),
    'verify_and_report': ('启动后台宿主测试和报告生成后立即返回。', {'run_id': {'type': 'string'}}, ['run_id']),
    'review': ('记录审查结论，不执行合并或推送。', {
        'run_id': {'type': 'string'}, 'decision': {'type': 'string', 'enum': ['approve', 'retry', 'halt']},
        'note': {'type': 'string'}}, ['run_id', 'decision']),
    'pause': ('暂停新派发；正在生成的桌面任务需点击停止。', {}, []),
    'resume': ('恢复普通暂停；安全熔断不能通过此接口解除。', {}, []),
    'status': ('查看控制器、绑定会话、代码过期自检与中文摘要。', {}, []),
    'ensure_worktree': ('幂等创建或复用固定 Worktree 槽位（默认 work）。', {
        'name': {'type': 'string'}}, []),
    'bind_session': ('绑定 Codex 桌面会话（支持 UUID 或 codex://threads/ 链接），强制校验 workspace-write 权限。', {
        'session_id': {'type': 'string'}, 'name': {'type': 'string'},
        'handoff': {'type': 'boolean'}, 'resume': {'type': 'boolean'}}, ['session_id']),
    'handoff_session': ('安全暂停并归档当前轮次以保留半成品供新会话接棒；若越界则立即熔断。', {
        'reason': {'type': 'string'}}, []),
    'integrate_approved': ('在用户明确确认后，将已 APPROVED 的 checkpoint 本地 cherry-pick 合入干净 main 并同步 work 工位（绝不自动 push）。', {
        'run_id': {'type': 'string'}, 'confirm': {'type': 'boolean'},
        'reset_worktree': {'type': 'boolean'}, 'preserve_binding': {'type': 'boolean'}}, ['run_id', 'confirm']),
}


def call_tool(bridge, name, arguments):
    if name not in TOOLS or not isinstance(arguments, dict):
        raise BridgeError('Unknown tool or invalid arguments')
    _, properties, required = TOOLS[name]
    if set(arguments) - set(properties) or set(required) - set(arguments):
        raise BridgeError('Unexpected or missing tool arguments')
    types = {'string': (str,), 'integer': (int,), 'number': (int, float), 'boolean': (bool,)}
    for key, value in arguments.items():
        rule = properties[key]
        if type(value) not in types[rule['type']]:
            raise BridgeError('Incorrect argument type: ' + key)
        if isinstance(value, str) and len(value) > 4000:
            raise BridgeError('Argument too long')
        if 'minimum' in rule and not rule['minimum'] <= value <= rule['maximum']:
            raise BridgeError('Argument out of range: ' + key)
        if 'enum' in rule and value not in rule['enum']:
            raise BridgeError('Invalid enum: ' + key)
    return getattr(bridge, name)(**arguments)


def _read_stdin_line():
    if hasattr(sys.stdin, 'buffer'):
        raw = sys.stdin.buffer.readline()
        if not raw:
            return ''
        if len(raw) > 128 * 1024:
            raise BridgeError('Request too large')
        return raw.decode('utf-8', errors='strict')
    line = sys.stdin.readline()
    if not line:
        return ''
    if len(line.encode('utf-8')) > 128 * 1024:
        raise BridgeError('Request too large')
    return line


def serve(bridge):
    while True:
        request = None
        try:
            line = _read_stdin_line()
            if not line:
                break
            request = json.loads(line)
            if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
                raise BridgeError('Invalid JSON-RPC request')
            method = request.get('method')
            if 'id' not in request:
                continue
            raw_params = request.get('params')
            if raw_params is None:
                params = {}
            elif isinstance(raw_params, dict):
                params = raw_params
            else:
                raise BridgeError('Invalid JSON-RPC params')
            if method == 'initialize':
                requested = params.get('protocolVersion', '2024-11-05')
                supported = {'2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25'}
                result = {'protocolVersion': requested if requested in supported else '2024-11-05',
                          'capabilities': {'tools': {'listChanged': False}},
                          'serverInfo': {'name': 'ai-loop', 'version': '1.1.0'}}
            elif method == 'ping':
                result = {}
            elif method == 'tools/list':
                result = {'tools': [
                    {'name': name, 'description': description, 'inputSchema': {
                        'type': 'object', 'properties': properties, 'required': required,
                        'additionalProperties': False}}
                    for name, (description, properties, required) in TOOLS.items()]}
            elif method == 'tools/call':
                raw_args = params.get('arguments')
                arguments = {} if raw_args is None else raw_args
                try:
                    payload = call_tool(bridge, params.get('name'), arguments)
                    result = {'content': [{'type': 'text', 'text': json.dumps(payload, ensure_ascii=False)}], 'isError': False}
                except (BridgeError, OSError, ValueError, TypeError) as exc:
                    result = {'content': [{'type': 'text', 'text': str(exc)}], 'isError': True}
            else:
                print(json.dumps({'jsonrpc': '2.0', 'id': request['id'],
                                  'error': {'code': -32601, 'message': 'Method not found'}}), flush=True)
                continue
            response = {'jsonrpc': '2.0', 'id': request['id'], 'result': result}
        except (ValueError, BridgeError, TypeError, UnicodeError) as exc:
            response = {'jsonrpc': '2.0', 'id': request.get('id') if isinstance(request, dict) else None,
                        'error': {'code': -32600, 'message': str(exc)}}
        print(json.dumps(response, ensure_ascii=False), flush=True)


def human_call(bridge, action, params):
    if action in TOOLS:
        return call_tool(bridge, action, params)
    if action == 'worktree-create':
        if set(params) != {'name'}:
            raise BridgeError('worktree-create requires only name')
        return bridge.create_worktree(params['name'])
    if action == 'worktree-reset':
        if set(params) != {'name'}:
            raise BridgeError('worktree-reset requires only name')
        return bridge.reset_worktree(params['name'])
    if action == 'worktree-clean':
        if set(params) != {'name'}:
            raise BridgeError('worktree-clean requires only name')
        return bridge.clean_worktree(params['name'])
    if action == 'bind':
        if not ({'worktree', 'session_id'} <= set(params) <= {'worktree', 'session_id', 'handoff'}):
            raise BridgeError('bind requires worktree and session_id (and optional boolean handoff)')
        return bridge.bind(params['worktree'], params['session_id'], handoff=params.get('handoff', False))
    if action == 'handoff':
        if set(params) - {'reason'}:
            raise BridgeError('handoff takes only optional reason')
        return bridge.handoff(params.get('reason', 'Human context handoff requested'))
    if action == 'make-smoke':
        if params:
            raise BridgeError('make-smoke takes no arguments')
        path = bridge.home / 'requests' / ('desktop-smoke-' + time.strftime('%Y%m%d-%H%M%S') + '.md')
        task = {'task_id': path.stem, 'mode': 'smoke', 'allow_paths': [], 'deny_paths': [],
                'test_ids': ['bridge-unit'], 'skills': []}
        text = '```json\n' + json.dumps(task, ensure_ascii=False, indent=2) + '\n```\n\n'
        text += '# 无害桌面冒烟\n\n读取 AGENTS.md 和 STATE，报告当前工作目录。不修改业务、工具、测试或配置。\n'
        text += '只写本轮摘要和 .done。摘要确认你是正在使用的 Codex 桌面会话，并列出本轮 run_id。\n'
        atomic_text(path, text)
        return {'task_path': str(path)}
    if action == 'recover':
        if set(params) != {'acknowledgement'} or params['acknowledgement'] != 'I stopped the desktop task and inspected the worktree':
            raise BridgeError('Explicit human acknowledgement required; see quickstart')
        with bridge.lock():
            board = bridge.board()
            if board['active']:
                state = bridge.get_run(board['active'])
                if state['phase'] not in ('HALTED', 'FAILED', 'PASSED'):
                    raise BridgeError('Worker may still be active; do not recover')
                state['human_recovery'] = params['acknowledgement']
                bridge.save_run(state)
            board.update(active=None, halted=False, paused=True, binding=None)
            atomic_json(bridge.board_path, board)
        return {'recovered': True, 'paused': True, 'instruction': 'Create a clean worktree and bind a new desktop session; then resume.'}
    if action == 'doctor':
        return {'python': sys.executable, 'python_version': sys.version.split()[0],
                'repo': str(bridge.repo), 'git': git(bridge.repo, '--version').strip(),
                'codex_home': os.environ.get('CODEX_HOME') or str(Path.home() / '.codex'),
                'controller': bridge.status(), 'policy_test_ids': list(bridge.policy()['tests'])}
    raise BridgeError('Unknown human command')


def main():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='strict')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True, help='Trusted controller repository; never the execution worktree')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--stdio', action='store_true')
    mode.add_argument('--call', choices=[*TOOLS, 'worktree-create', 'worktree-reset', 'worktree-clean',
                                         'bind', 'handoff', 'make-smoke', 'recover', 'doctor'])
    parser.add_argument('--request', help='UTF-8 JSON argument file, avoiding shell quoting')
    args = parser.parse_args()
    bridge = Bridge(args.repo)
    if args.stdio:
        serve(bridge)
    else:
        try:
            params = read_json(args.request) if args.request else {}
            print(json.dumps(human_call(bridge, args.call, params), ensure_ascii=False, indent=2))
        except (BridgeError, OSError, ValueError, TypeError) as exc:
            print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
            raise SystemExit(1)


if __name__ == '__main__':
    main()
