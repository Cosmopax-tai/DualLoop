"""Read-only drift checker and explicit opt-in sync/init helper for portable ai-loop assets."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import uuid

from core import BridgeError, no_links

SOURCE_ROOT = Path(__file__).resolve().parents[2]
PORTABLE_FILES = (
    'tools/ai_loop/bridge.py',
    'tools/ai_loop/core.py',
    'tools/ai_loop/worker.py',
    'tools/ai_loop/sync.py',
    'tools/ai_loop/worktree.ps1',
    'tools/ai_loop/templates/STATE.md',
    'tools/ai_loop/templates/task.md',
    'tools/ai_loop/tests/test_bridge.py',
    '.agents/workflows/ai-loop.md',
    '.agents/skills/ai-loop-controller/SKILL.md',
)
OPTIONAL_PORTABLE_FILES = (
    'tools/ai_loop/templates/handoff.md',
)
PROJECT_OWNED_FILES = (
    'AGENTS.md',
    'tools/ai_loop/policy.json',
)
REQUIRED_GITIGNORE_ENTRIES = ('.ai-loop/', '__pycache__/', '*.py[cod]')
MCP_ENABLED_TOOLS = (
    'dispatch',
    'poll',
    'wait',
    'verify_and_report',
    'review',
    'pause',
    'resume',
    'status',
    'ensure_worktree',
    'bind_session',
    'handoff_session',
    'integrate_approved',
)
SKILL_REL = '.agents/skills/ai-loop-controller/SKILL.md'


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _atomic_bytes(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    with temp.open('wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def _sync_one(src_file, dst_file, root, apply):
    no_links(dst_file, root)
    if not dst_file.exists():
        status = 'MISSING'
    elif _sha256(src_file) != _sha256(dst_file):
        status = 'OUTDATED'
    else:
        status = 'IN_SYNC'
    if apply and status != 'IN_SYNC':
        _atomic_bytes(dst_file, src_file.read_bytes())
        return 'UPDATED'
    return status


def _ensure_gitignore(repo, apply):
    target = repo / '.gitignore'
    no_links(target, repo)
    if target.exists():
        existing_text = target.read_text(encoding='utf-8')
    else:
        existing_text = ''
    existing_lines = {line.strip() for line in existing_text.splitlines() if line.strip()}
    missing = [entry for entry in REQUIRED_GITIGNORE_ENTRIES if entry not in existing_lines]
    if not missing:
        return 'IN_SYNC', []
    if not apply:
        return 'NEEDS_APPEND', missing
    prefix = '' if (not existing_text or existing_text.endswith('\n')) else '\n'
    appended = existing_text + prefix + '\n'.join(missing) + '\n'
    _atomic_bytes(target, appended.encode('utf-8'))
    return 'UPDATED', missing


def build_mcp_config_snippet(target_repo, server_name=None):
    repo = Path(target_repo).resolve()
    if not server_name:
        slug = re.sub(r'[^a-z0-9]+', '-', repo.name.lower()).strip('-')
        server_name = f'ai-loop-{slug}' if slug else 'ai-loop'
    codex_home = os.environ.get('CODEX_HOME') or str(Path.home() / '.codex')
    return {
        'mcpServers': {
            server_name: {
                'command': sys.executable,
                'args': ['-X', 'utf8', '-B', str(repo / 'tools' / 'ai_loop' / 'bridge.py'),
                         '--repo', str(repo), '--stdio'],
                'cwd': str(repo),
                'env': {
                    'PYTHONUTF8': '1',
                    'PYTHONIOENCODING': 'utf-8',
                    'CODEX_HOME': codex_home,
                },
                'enabledTools': list(MCP_ENABLED_TOOLS),
            }
        }
    }


def sync_targets(source_root=SOURCE_ROOT, target_repos=(), global_skill_dir=None, apply=False,
                 init=False, server_name=None):
    source = Path(source_root).resolve()
    if not source.is_dir():
        raise BridgeError(f'Source repository not found: {source}')
    repos_report = []
    all_in_sync = True
    for raw_repo in target_repos:
        repo = Path(raw_repo).resolve()
        if not repo.is_dir():
            raise BridgeError(f'Target repository not found: {repo}')
        files_report = {}
        for rel in PORTABLE_FILES:
            src_file = source / rel
            if not src_file.is_file():
                raise BridgeError(f'Portable source file missing: {src_file}')
            outcome = _sync_one(src_file, repo / rel, repo, apply)
            files_report[rel] = outcome
            if outcome in ('MISSING', 'OUTDATED'):
                all_in_sync = False
        for rel in OPTIONAL_PORTABLE_FILES:
            src_file = source / rel
            if not src_file.is_file():
                continue
            outcome = _sync_one(src_file, repo / rel, repo, apply)
            files_report[rel] = outcome
            if outcome in ('MISSING', 'OUTDATED'):
                all_in_sync = False
        preserved = {}
        for rel in PROJECT_OWNED_FILES:
            target_file = repo / rel
            no_links(target_file, repo)
            if target_file.exists():
                preserved[rel] = 'EXISTS_PRESERVED'
            elif init:
                src_file = source / rel
                if not src_file.is_file():
                    raise BridgeError(f'Init source file missing: {src_file}')
                if apply:
                    _atomic_bytes(target_file, src_file.read_bytes())
                    preserved[rel] = 'INITIALIZED'
                else:
                    preserved[rel] = 'MISSING_INIT'
                    all_in_sync = False
            else:
                preserved[rel] = 'MISSING_MANUAL_SETUP'
        entry = {'repo': str(repo), 'files': files_report, 'project_owned': preserved}
        if init:
            gi_status, gi_missing = _ensure_gitignore(repo, apply)
            entry['gitignore'] = {'status': gi_status, 'missing': gi_missing}
            if gi_status == 'NEEDS_APPEND':
                all_in_sync = False
            entry['mcp_config_snippet'] = build_mcp_config_snippet(repo, server_name=server_name)
        repos_report.append(entry)

    global_report = None
    if global_skill_dir is not None:
        base = Path(global_skill_dir).resolve()
        if not base.exists():
            if not apply:
                skill_root = base if base.name == 'ai-loop-controller' else base / 'ai-loop-controller'
                global_report = {'target': str(skill_root / 'SKILL.md'), 'status': 'MISSING'}
                all_in_sync = False
            else:
                base.mkdir(parents=True, exist_ok=True)
        if global_report is None:
            if not base.is_dir():
                raise BridgeError(f'Global skill path is not a directory: {base}')
            skill_root = base if base.name == 'ai-loop-controller' else base / 'ai-loop-controller'
            src_skill = source / SKILL_REL
            if not src_skill.is_file():
                raise BridgeError(f'Source skill missing: {src_skill}')
            dst_skill = skill_root / 'SKILL.md'
            outcome = _sync_one(src_skill, dst_skill, base, apply)
            if outcome in ('MISSING', 'OUTDATED'):
                all_in_sync = False
            global_report = {'target': str(dst_skill), 'status': outcome}

    return {'source': str(source), 'apply': bool(apply), 'init': bool(init), 'in_sync': all_in_sync,
            'repos': repos_report, 'global_skill': global_report}


def main():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='strict')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', default=str(SOURCE_ROOT), help='Control base repository path')
    parser.add_argument('--target-repo', action='append', default=[], help='Target business repository path (repeatable)')
    parser.add_argument('--global-skill-dir', help='Global skills root or ai-loop-controller directory')
    parser.add_argument('--apply', action='store_true', help='Write updates atomically; omit for read-only check')
    parser.add_argument('--init', action='store_true',
                        help='Bootstrap missing AGENTS.md, policy.json, and .gitignore entries without overwriting existing files')
    parser.add_argument('--server-name', help='Optional MCP server key name for generated snippet')
    parser.add_argument('--json', action='store_true', help='Output JSON summary')
    args = parser.parse_args()
    if not args.target_repo and not args.global_skill_dir:
        parser.error('Specify at least one --target-repo or --global-skill-dir')
    try:
        report = sync_targets(args.source, target_repos=args.target_repo,
                              global_skill_dir=args.global_skill_dir, apply=args.apply,
                              init=args.init, server_name=args.server_name)
    except (BridgeError, OSError, ValueError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        mode = 'APPLY' if report['apply'] else 'CHECK'
        init_tag = '+INIT' if report['init'] else ''
        print(f"[{mode}{init_tag}] source={report['source']} in_sync={report['in_sync']}")
        for item in report['repos']:
            print(f"Repo: {item['repo']}")
            for rel, st in item['files'].items():
                print(f"  {st:10s} {rel}")
            for rel, st in item['project_owned'].items():
                print(f"  {st:20s} {rel}")
            if 'gitignore' in item:
                missing_text = ', '.join(item['gitignore']['missing']) or 'none'
                print(f"  {item['gitignore']['status']:20s} .gitignore (missing: {missing_text})")
            if 'mcp_config_snippet' in item:
                print('  MCP config snippet (merge into mcp_config.json):')
                print(json.dumps(item['mcp_config_snippet'], ensure_ascii=False, indent=2))
        if report['global_skill']:
            print(f"Global skill: {report['global_skill']['status']} {report['global_skill']['target']}")
    if not report['in_sync'] and not report['apply']:
        raise SystemExit(2)


if __name__ == '__main__':
    main()
