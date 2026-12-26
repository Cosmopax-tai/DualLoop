"""Trusted host controller. No command strings or executable paths come from MCP."""
from __future__ import annotations

from collections import deque
from contextlib import AbstractContextManager
import difflib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid

SOURCE = Path(__file__).resolve().parent
TERMINAL = {'PASSED', 'FAILED', 'HALTED', 'APPROVED', 'RETRY', 'HANDOFF'}
PROTECTED = ('.git/', '.agents/', 'tools/ai_loop/', 'AGENTS.md', '.gitignore',
             '.gitmodules', '.codex/', '.github/', '.env', 'package.json',
             'package-lock.json', 'pyproject.toml', 'requirements.txt', 'go.mod', 'go.sum')


class BridgeError(RuntimeError):
    pass


def utf8_env():
    return {**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8', 'GIT_TERMINAL_PROMPT': '0'}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    with temp.open('w', encoding='utf-8', newline='\n') as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def atomic_json(path, data):
    atomic_text(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def read_json(path):
    path = Path(path)
    if path.stat().st_size > 2 * 1024 * 1024:
        raise BridgeError(f'JSON too large: {path.name}')
    with path.open(encoding='utf-8') as stream:
        return json.load(stream)


def git(repo, *args, env=None, check=True):
    """Single Git gateway: UTF-8, literal paths, no shell, no quoted file names."""
    literal = [] if args[0] == 'check-ignore' else ['--literal-pathspecs']
    command = [shutil.which('git') or 'git', '-c', 'core.quotepath=false',
               '-c', 'i18n.logOutputEncoding=utf-8', *literal, '-C', str(repo), *args]
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={**utf8_env(), **(env or {})}, timeout=60, shell=False)
    try:
        stdout = result.stdout.decode('utf-8', errors='strict')
        stderr = result.stderr.decode('utf-8', errors='strict')
    except UnicodeDecodeError as exc:
        raise BridgeError('Git UTF-8 decoding failed; refusing path validation') from exc
    if check and result.returncode:
        raise BridgeError(f'Git {args[0]} failed: {stderr.strip()}')
    return stdout


def git_paths(repo, *args):
    return [p for p in git(repo, *args).split('\0') if p]


def below(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def no_links(path, root):
    path, root = Path(path), Path(root)
    if '..' in path.parts or '..' in root.parts:
        raise BridgeError('Parent traversal is forbidden')
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise BridgeError('Path is not lexically inside the permitted root') from exc
    if not below(path, root):
        raise BridgeError(f'Path escapes root: {path}')
    current = path
    while current != root:
        if current.is_symlink() or (hasattr(current, 'is_junction') and current.is_junction()):
            raise BridgeError(f'Links/junctions are forbidden: {current}')
        if current.parent == current:
            raise BridgeError('Path has no permitted parent')
        current = current.parent


def process_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x100000, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5
        try:
            return kernel.WaitForSingleObject(handle, 0) == 258
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def canonical_path(path):
    text = str(Path(path).resolve())
    if text.startswith('\\\\?\\'):
        text = text[4:]
    return os.path.normcase(text).rstrip('\\/')


def normalize_session_id(raw):
    """Accept an exact UUID or codex://threads/<UUID> URI and return lowercase canonical UUID."""
    if not isinstance(raw, str):
        raise BridgeError('Session must be a valid UUID or codex://threads/<UUID> link')
    match = re.fullmatch(
        r'(?:codex://threads/)?([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?:[/?#].*)?',
        raw.strip(),
        re.IGNORECASE,
    )
    if not match:
        raise BridgeError('Session must be a valid UUID or codex://threads/<UUID> link')
    return str(uuid.UUID(match.group(1)))


_NOTIFY_PS_SCRIPT = (
    "Add-Type -AssemblyName System.Windows.Forms; "
    "Add-Type -AssemblyName System.Drawing; "
    "$n = New-Object System.Windows.Forms.NotifyIcon; "
    "$n.Icon = if ($env:AI_LOOP_NOTIFY_ICON -eq 'error') { [System.Drawing.SystemIcons]::Error } else { [System.Drawing.SystemIcons]::Information }; "
    "$n.BalloonTipIcon = if ($env:AI_LOOP_NOTIFY_ICON -eq 'error') { [System.Windows.Forms.ToolTipIcon]::Error } else { [System.Windows.Forms.ToolTipIcon]::Info }; "
    "$n.BalloonTipTitle = $env:AI_LOOP_NOTIFY_TITLE; "
    "$n.BalloonTipText = $env:AI_LOOP_NOTIFY_BODY; "
    "$n.Visible = $true; "
    "$n.ShowBalloonTip(4000); "
    "Start-Sleep -Milliseconds 4500; "
    "$n.Dispose()"
)


def _send_windows_notification(title, message, *, sound=True, toast=True, level='info'):
    """Fire-and-forget native Windows sound and tray balloon notification without third-party dependencies."""
    if os.name != 'nt':
        return False
    triggered = False
    if sound:
        def _beep():
            try:
                import winsound
                flag = winsound.MB_ICONHAND if level == 'error' else winsound.MB_ICONASTERISK
                winsound.MessageBeep(flag)
            except Exception:
                pass
        threading.Thread(target=_beep, daemon=True).start()
        triggered = True
    if toast:
        ps = shutil.which('powershell.exe')
        if ps:
            env = {
                **utf8_env(),
                'AI_LOOP_NOTIFY_TITLE': str(title)[:120],
                'AI_LOOP_NOTIFY_BODY': str(message)[:240],
                'AI_LOOP_NOTIFY_ICON': 'error' if level == 'error' else 'info',
            }
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            notify_cwd = os.environ.get('SystemRoot') or os.environ.get('TEMP') or None
            subprocess.Popen(
                [ps, '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', _NOTIFY_PS_SCRIPT],
                cwd=notify_cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                shell=False, creationflags=flags,
            )
            triggered = True
    return triggered


def notify_event(policy, title, message, level='info'):
    if os.environ.get('AI_LOOP_DISABLE_NOTIFY') == '1':
        return False
    cfg = policy.get('notifications') if isinstance(policy, dict) else None
    if not isinstance(cfg, dict) or cfg.get('enabled') is not True:
        return False
    sound = cfg.get('sound', True) is True
    toast = cfg.get('toast', True) is True
    if not sound and not toast:
        return False
    try:
        return bool(_send_windows_notification(title, message, sound=sound, toast=toast, level=level))
    except Exception:
        return False


def find_native_codex():
    """Locate native codex.exe on PATH or inside npm's platform vendor package; never return .cmd/Shell wrappers."""
    executable = shutil.which('codex.exe')
    if executable:
        return str(Path(executable).resolve())
    if os.name == 'nt':
        machine = platform.machine().casefold()
        pkg, triple = (('codex-win32-arm64', 'aarch64-pc-windows-msvc')
                       if machine in ('arm64', 'aarch64')
                       else ('codex-win32-x64', 'x86_64-pc-windows-msvc'))
        roots = []
        for name in ('codex.cmd', 'codex'):
            wrapper = shutil.which(name)
            if wrapper:
                roots.append(Path(wrapper).resolve().parent)
        if os.environ.get('APPDATA'):
            roots.append(Path(os.environ['APPDATA']) / 'npm')
        seen = set()
        for root in roots:
            key = canonical_path(root)
            if key in seen:
                continue
            seen.add(key)
            for candidate in (
                root / 'node_modules' / '@openai' / 'codex' / 'node_modules' / '@openai' / pkg / 'vendor' / triple / 'bin' / 'codex.exe',
                root / 'node_modules' / '@openai' / pkg / 'vendor' / triple / 'bin' / 'codex.exe',
                root / 'node_modules' / '@openai' / 'codex' / 'vendor' / triple / 'bin' / 'codex.exe',
            ):
                if candidate.is_file() and candidate.suffix.casefold() == '.exe':
                    return str(candidate.resolve())
    raise BridgeError('Native codex.exe not found; .cmd/Shell wrappers are not used')


def is_session_visualization_dir(codex_home, session_id, candidate):
    """Allow Codex desktop's per-session visualization output directory under CODEX_HOME/visualizations."""
    if not candidate or '..' in Path(candidate).parts:
        return False
    vis_root = (Path(codex_home) / 'visualizations').resolve()
    try:
        rel = Path(candidate).resolve().relative_to(vis_root)
    except ValueError:
        return False
    return (len(rel.parts) == 4 and bool(re.fullmatch(r'\d{4}', rel.parts[0]))
            and bool(re.fullmatch(r'\d{2}', rel.parts[1])) and bool(re.fullmatch(r'\d{2}', rel.parts[2]))
            and rel.parts[3].casefold() == session_id.casefold())


def verify_session_metadata(codex_home, session_id, worktree):
    """Read-only preflight for this installed desktop's native session database."""
    databases = sorted(Path(codex_home).glob('state_*.sqlite'), reverse=True)
    for database in databases:
        try:
            con = sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=2)
            try:
                con.execute('PRAGMA query_only=ON')
                row = con.execute('SELECT cwd, sandbox_policy FROM threads WHERE id=?', (session_id,)).fetchone()
            finally:
                con.close()
        except sqlite3.Error:
            continue
        if row is None:
            continue
        if canonical_path(row[0]) != canonical_path(worktree):
            raise BridgeError('Desktop session cwd does not match the execution worktree; change it in the desktop UI')
        try:
            policy = json.loads(row[1])
        except (ValueError, TypeError) as exc:
            raise BridgeError('Unknown desktop permission metadata; cannot verify isolation') from exc
        if isinstance(policy, dict) and policy.get('type') == 'managed':
            fs = policy.get('file_system', {})
            if fs.get('type') != 'restricted':
                raise BridgeError('Managed profile does not restrict filesystem writes')
            workspace_write = False
            for entry in fs.get('entries', []):
                if entry.get('access') != 'write':
                    continue
                path = entry.get('path', {})
                if path.get('type') == 'special' and path.get('value', {}).get('kind') in ('tmpdir', 'slash_tmp'):
                    continue
                if path.get('type') == 'path' and is_session_visualization_dir(codex_home, session_id, path.get('path', '')):
                    continue
                if path.get('type') != 'path' or not below(path.get('path', ''), worktree):
                    raise BridgeError('Managed profile permits writes outside the execution worktree')
                workspace_write |= canonical_path(path['path']) == canonical_path(worktree)
            if not workspace_write:
                raise BridgeError('Managed profile does not grant execution-worktree writes')
            return {'cwd': str(worktree), 'sandbox_type': 'workspace-write', 'profile_format': 'managed'}
        if not isinstance(policy, dict) or policy.get('type') != 'workspace-write':
            raise BridgeError('Desktop session must use workspace-write; unrestricted/read-only sessions are not execution bindings')
        for root in policy.get('writable_roots', []):
            if not below(root, worktree):
                raise BridgeError('Desktop has an additional writable root outside the execution worktree')
        return {'cwd': str(worktree), 'sandbox_type': policy['type']}
    raise BridgeError('Cannot find readable desktop session metadata; do not edit the database manually')


def normalized_rule(value):
    if not isinstance(value, str) or not value or '\\' in value or ':' in value:
        raise BridgeError('Allow/deny paths must be relative POSIX paths')
    parts = value.rstrip('/').split('/')
    if any(p in ('', '.', '..') for p in parts) or any(c in value for c in '*?[]\0\r\n'):
        raise BridgeError(f'Invalid boundary path: {value!r}')
    return value.casefold()


def matches(path, rule):
    path = path.casefold()
    return path.startswith(rule) if rule.endswith('/') else path == rule


def existing_test(path):
    name = PurePosixPath(path).name.casefold()
    parts = {p.casefold() for p in PurePosixPath(path).parts}
    return bool(parts & {'tests', 'test', '__tests__'} or name.startswith('test_') or
                re.search(r'(_test\.|\.test\.|\.spec\.)', name))


class FileLock(AbstractContextManager):
    """OS releases this advisory lock even if a worker dies."""
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open('a+b')
        if self.file.tell() == 0:
            self.file.write(b'0')
            self.file.flush()
        self.file.seek(0)
        deadline = time.monotonic() + 2
        while True:
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.monotonic() > deadline:
                    self.file.close()
                    raise BridgeError('Controller busy; retry the same request')
                time.sleep(.02)

    def __exit__(self, *exc):
        self.file.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        self.file.close()


def run_bounded(argv, cwd, timeout, tail_bytes):
    """Drain both output streams continuously; retain a bounded tail in memory."""
    chunks = deque()
    total = 0
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    process = subprocess.Popen(argv, cwd=cwd, env=utf8_env(), shell=False,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               creationflags=flags, start_new_session=os.name != 'nt')

    def drain():
        nonlocal total
        while True:
            chunk = process.stdout.read(4096)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            while total > tail_bytes and chunks:
                excess = total - tail_bytes
                if excess >= len(chunks[0]):
                    total -= len(chunks.popleft())
                else:
                    chunks[0] = chunks[0][excess:]
                    total -= excess
        process.stdout.close()

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    timed_out = False
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        if os.name == 'nt':
            # Only the process tree created above is eligible for termination.
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=flags, timeout=10)
        else:
            import signal
            os.killpg(process.pid, signal.SIGKILL)
        process.kill()
        process.wait(timeout=10)
    reader.join(timeout=10)
    if reader.is_alive():
        raise BridgeError('A child retained the output pipe after process exit')
    raw = b''.join(chunks)
    # Logs may contain legacy program encodings; never apply this fallback to paths.
    text = raw.decode('utf-8', errors='backslashreplace')
    return {'exit_code': process.returncode, 'timed_out': timed_out, 'tail': text}


class Bridge:
    def __init__(self, repo):
        self.repo = Path(repo).resolve()
        self.home = self.repo / '.ai-loop'
        self.home.mkdir(parents=True, exist_ok=True)
        no_links(self.home, self.repo)
        self.board_path = self.home / 'controller.json'
        self.policy_path = self.repo / 'tools' / 'ai_loop' / 'policy.json'
        self._children = []
        self._boot_hashes = self.trusted_hashes()

    def _safe_policy(self):
        try:
            return self.policy()
        except (BridgeError, OSError, ValueError, TypeError):
            return {}

    def lock(self):
        return FileLock(self.home / 'controller.lock')

    def board(self):
        return read_json(self.board_path) if self.board_path.exists() else {
            'paused': False, 'halted': False, 'active': None, 'binding': None, 'rounds': {}}

    def policy(self):
        data = read_json(self.policy_path)
        if not isinstance(data.get('tests'), dict):
            raise BridgeError('Policy needs a tests map')
        return data

    def _validate_worktree_name(self, name):
        if not isinstance(name, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,47}', name):
            raise BridgeError('Worktree name must be lowercase letters, digits and hyphens')

    def _branch_exists(self, branch):
        return bool(git(self.repo, 'rev-parse', '--verify', '--quiet', 'refs/heads/' + branch, check=False).strip())

    def _assert_linked_worktree(self, worktree):
        worktree = Path(worktree).resolve()
        if not below(worktree, self.home / 'worktrees'):
            raise BridgeError('Use a worktree created beneath this controller .ai-loop/worktrees')
        no_links(worktree, self.repo)
        common = git(self.repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').strip()
        other = git(worktree, 'rev-parse', '--path-format=absolute', '--git-common-dir').strip()
        if Path(common).resolve() != Path(other).resolve() or not (worktree / '.git').is_file():
            raise BridgeError('Target is not an isolated linked worktree of this repository')
        return worktree

    def _assert_worktree_integrated_and_clean(self, path, branch):
        if path.exists():
            if git(path, 'status', '--porcelain', '--untracked-files=all').strip():
                raise BridgeError('Worktree has uncommitted changes; inspect, commit, or discard manually before resetting/cleaning')
        if self._branch_exists(branch):
            unmerged = int(git(self.repo, 'rev-list', '--count', f'HEAD..{branch}').strip() or '0')
            if unmerged > 0:
                raise BridgeError(
                    f'Branch {branch} has {unmerged} unmerged commit(s) not in controller HEAD; integrate or delete branch manually'
                )

    def create_worktree(self, name):
        self._validate_worktree_name(name)
        git(self.repo, 'rev-parse', '--verify', 'HEAD')
        path = self.home / 'worktrees' / name
        if path.exists():
            raise BridgeError('Worktree path already exists; reuse via worktree-reset or remove via worktree-clean')
        branch = 'ai-loop/' + name
        if self._branch_exists(branch):
            raise BridgeError(
                f'Worktree branch {branch} already exists; run worktree-clean (or worktree.ps1 -Action clean -Name {name}) after verifying integration, or choose a new name'
            )
        ignored = git(self.repo, 'check-ignore', '--', str(self.home)).strip()
        if not ignored:
            raise BridgeError('.ai-loop must be ignored before creating a worktree')
        path.parent.mkdir(parents=True, exist_ok=True)
        no_links(path.parent, self.repo)
        git(self.repo, 'worktree', 'add', '-b', branch, str(path))
        template = self.repo / 'tools' / 'ai_loop' / 'templates' / 'STATE.md'
        if template.exists():
            atomic_text(path / '.ai-loop' / 'STATE.md', template.read_text(encoding='utf-8'))
        return {'worktree': str(path), 'branch': branch,
                'instruction': 'Open this same path in both desktop apps, then bind a dedicated session.'}

    def ensure_worktree(self, name='work'):
        """Idempotently create or reuse a linked worktree slot for the controller."""
        self._validate_worktree_name(name)
        path = self.home / 'worktrees' / name
        branch = 'ai-loop/' + name
        if path.exists():
            worktree = self._assert_linked_worktree(path)
            state_file = worktree / '.ai-loop' / 'STATE.md'
            template = self.repo / 'tools' / 'ai_loop' / 'templates' / 'STATE.md'
            if not state_file.exists() and template.exists():
                atomic_text(state_file, template.read_text(encoding='utf-8'))
            return {
                'worktree': str(worktree),
                'branch': branch,
                'created': False,
                'reused': True,
                'instruction': 'Reuse this same path in both desktop apps; bind a Codex session if needed.',
            }
        created = self.create_worktree(name)
        return {**created, 'created': True, 'reused': False}

    def reset_worktree(self, name, *, preserve_binding=False):
        """Safely fast-forward/reset a clean, integrated worktree slot to controller HEAD for reuse."""
        self._validate_worktree_name(name)
        path = self.home / 'worktrees' / name
        branch = 'ai-loop/' + name
        with self.lock():
            board = self.board()
            if board['active']:
                raise BridgeError('Cannot reset worktree while a round is active')
            if not path.exists():
                raise BridgeError('Worktree does not exist; use worktree-create')
            worktree = self._assert_linked_worktree(path)
            self._assert_worktree_integrated_and_clean(worktree, branch)
            head = git(self.repo, 'rev-parse', 'HEAD').strip()
            git(worktree, 'checkout', '-B', branch, head)
            for sub in ('runs', 'requests'):
                sub_dir = worktree / '.ai-loop' / sub
                if sub_dir.exists():
                    no_links(sub_dir, worktree)
                    shutil.rmtree(sub_dir)
            state_file = worktree / '.ai-loop' / 'STATE.md'
            template = self.repo / 'tools' / 'ai_loop' / 'templates' / 'STATE.md'
            if not state_file.exists() and template.exists():
                atomic_text(state_file, template.read_text(encoding='utf-8'))
            binding = board.get('binding')
            binding_matches = bool(binding and canonical_path(binding['worktree']) == canonical_path(worktree))
            binding_cleared = bool(binding_matches and not preserve_binding)
            if binding_cleared:
                board['binding'] = None
            handoff_cleared = bool(
                board.get('handoff_worktree') and canonical_path(board['handoff_worktree']) == canonical_path(worktree)
            )
            if handoff_cleared:
                board['handoff_worktree'] = None
            if binding_cleared or handoff_cleared:
                atomic_json(self.board_path, board)
        return {'reset': True, 'worktree': str(worktree), 'branch': branch, 'head': head,
                'binding_cleared': binding_cleared,
                'binding_preserved': bool(binding_matches and preserve_binding),
                'instruction': ('Worktree slot reset to controller HEAD; existing Codex binding preserved.'
                                if (binding_matches and preserve_binding)
                                else 'Open a new blank chat in Codex desktop (workspace-write) for this existing worktree folder, then run bind.')}

    def clean_worktree(self, name):
        """Safely remove an integrated, clean worktree and its ai-loop/<name> branch."""
        self._validate_worktree_name(name)
        path = self.home / 'worktrees' / name
        branch = 'ai-loop/' + name
        with self.lock():
            board = self.board()
            if board['active']:
                raise BridgeError('Cannot clean worktree while a round is active')
            git(self.repo, 'worktree', 'prune')
            removed_worktree = False
            deleted_branch = False
            resolved_path = path.resolve() if path.exists() else path
            if path.exists():
                resolved_path = self._assert_linked_worktree(path)
                self._assert_worktree_integrated_and_clean(resolved_path, branch)
                git(self.repo, 'worktree', 'remove', str(resolved_path))
                removed_worktree = True
            if self._branch_exists(branch):
                self._assert_worktree_integrated_and_clean(resolved_path, branch)
                git(self.repo, 'branch', '-d', branch)
                deleted_branch = True
            if not removed_worktree and not deleted_branch:
                raise BridgeError(f'Neither worktree {name} nor branch {branch} exists')
            binding = board.get('binding')
            binding_cleared = bool(binding and canonical_path(binding['worktree']) == canonical_path(resolved_path))
            if binding_cleared:
                board['binding'] = None
            if board.get('handoff_worktree') and canonical_path(board['handoff_worktree']) == canonical_path(resolved_path):
                board['handoff_worktree'] = None
            if binding_cleared or board.get('handoff_worktree') is None:
                atomic_json(self.board_path, board)
        return {'cleaned': True, 'worktree': str(resolved_path), 'branch': branch,
                'removed_worktree': removed_worktree, 'deleted_branch': deleted_branch,
                'binding_cleared': binding_cleared}

    def bind(self, worktree, session_id, *, handoff=False, check_session=True, queue_argv=None):
        """Human-only setup. check_session/queue_argv are never exposed through MCP."""
        if type(handoff) is not bool:
            raise BridgeError('handoff must be a boolean')
        session_id = normalize_session_id(session_id)
        worktree = self._assert_linked_worktree(worktree)
        dirty = bool(git(worktree, 'status', '--porcelain', '--untracked-files=all').strip())
        if dirty and not handoff:
            raise BridgeError('Worktree must be clean at binding')
        codex_home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex').resolve()
        if check_session:
            index = codex_home / 'session_index.jsonl'
            found = False
            if index.exists():
                with index.open(encoding='utf-8') as stream:
                    for line in stream:
                        try:
                            found |= json.loads(line).get('id') == session_id
                        except json.JSONDecodeError:
                            continue
            if not found:
                raise BridgeError('Session is absent from this Windows CODEX_HOME index')
            verify_session_metadata(codex_home, session_id, worktree)
        if queue_argv is None:
            queue_argv = [find_native_codex()]
        with self.lock():
            board = self.board()
            if board['active']:
                raise BridgeError('Cannot rebind an active round')
            if board['halted']:
                raise BridgeError('Safety halt active; inspect and run recover manually')
            if handoff and dirty:
                has_handoff = bool(board.get('handoff_worktree') and canonical_path(board['handoff_worktree']) == canonical_path(worktree))
                has_retry = any(self.get_run(rid).get('phase') == 'RETRY' for rid in board.get('rounds', {}).values())
                if not (has_handoff or has_retry or board['paused']):
                    raise BridgeError('Dirty rebind requires pause, handoff, or an explicit retry state')
            board['binding'] = {'worktree': str(worktree), 'session_id': session_id,
                                'codex_home': str(codex_home), 'queue_argv': queue_argv,
                                'verify_session': check_session}
            atomic_json(self.board_path, board)
        return {'bound': True, 'handoff': handoff, 'worktree': str(worktree), 'session_id': session_id,
                'codex_home': str(codex_home), 'desktop_cwd_requires_smoke_verification': True}

    def handoff(self, reason='Human context handoff requested'):
        """Safely pause and archive an interrupted round so a fresh Codex session can take over."""
        if reason is None or reason == '':
            reason = 'Human context handoff requested'
        if not isinstance(reason, str) or len(reason) > 4000:
            raise BridgeError('Invalid handoff reason')
        state = None
        active_phase = None
        with self.lock():
            board = self.board()
            if board['halted']:
                raise BridgeError('Safety halt active; inspect and run recover manually')
            active_id = board['active']
            target_worktree = board['binding']['worktree'] if board.get('binding') else None
            if active_id:
                state = self.get_run(active_id)
                active_phase = state['phase']
                if active_phase in ('VERIFYING', 'FINALIZING'):
                    raise BridgeError('Verification or finalization in progress; wait for completion before handoff')
                if active_phase == 'HALTED':
                    raise BridgeError('Safety halt active; inspect and run recover manually')
                target_worktree = state['worktree']
                state['worker_token'] = str(uuid.uuid4())
                self.save_run(state)
            else:
                if not target_worktree:
                    raise BridgeError('No bound worktree to mark for handoff')
                self._assert_linked_worktree(target_worktree)
        if state is not None:
            changes, violations = self.inspect_changes(state)
            if violations:
                self.finalize(state, 'HALTED', 'Boundary violation during handoff', changes, violations,
                              'Handoff refused due to boundary violation.\n')
                raise BridgeError('Boundary violation during handoff; controller halted')
            if active_phase in ('DISPATCHING', 'WAITING', 'READY'):
                self.finalize(state, 'HANDOFF', reason, changes, [], 'Tests not run (human handoff).\n')
            else:
                state['handoff_reason'] = reason
                self.save_run(state)
        with self.lock():
            board = self.board()
            if board['halted']:
                raise BridgeError('Safety halt active; inspect and run recover manually')
            board['active'] = None
            board['paused'] = True
            board['handoff_worktree'] = str(target_worktree)
            atomic_json(self.board_path, board)
        return {'handoff': True, 'paused': True, 'worktree': str(target_worktree),
                'previous_run_id': active_id,
                'instruction': 'Open a new blank chat in Codex desktop on this worktree, run rebind with the new session_id, update STATE.md, and resume.'}

    def bind_session(self, session_id, name='work', handoff=False, resume=False):
        """Controlled MCP wrapper that always enforces Codex session metadata verification."""
        self._validate_worktree_name(name)
        if type(handoff) is not bool or type(resume) is not bool:
            raise BridgeError('handoff and resume must be booleans')
        path = self.home / 'worktrees' / name
        if not path.exists():
            raise BridgeError('Worktree does not exist; call ensure_worktree first')
        result = self.bind(str(path), session_id, handoff=handoff, check_session=True)
        resumed = False
        if resume:
            self.resume()
            resumed = True
        return {**result, 'resumed': resumed}

    def handoff_session(self, reason='Human context handoff requested'):
        """Controlled MCP wrapper for safe context handoff."""
        result = self.handoff(reason=reason)
        return {**result, 'handoff_template': 'tools/ai_loop/templates/handoff.md'}

    def integrate_approved(self, run_id, confirm, reset_worktree=True, preserve_binding=True):
        """Controlled local cherry-pick of an explicitly approved checkpoint into clean main; never pushes."""
        if type(confirm) is not bool or type(reset_worktree) is not bool or type(preserve_binding) is not bool:
            raise BridgeError('confirm, reset_worktree, and preserve_binding must be booleans')
        if confirm is not True:
            raise BridgeError('Explicit human confirmation is required before integrating into main')
        with self.lock():
            board = self.board()
            if board['halted']:
                raise BridgeError('Safety halt active; inspect and run recover manually')
            if board['active']:
                raise BridgeError('Cannot integrate while a round is active')
            state = self.get_run(run_id)
            if state.get('integrated_commit'):
                return {
                    'integrated': True,
                    'already_integrated': True,
                    'run_id': run_id,
                    'checkpoint': state.get('checkpoint'),
                    'branch': state.get('integrated_branch'),
                    'commit': state['integrated_commit'],
                    'worktree_reset': state.get('integrated_reset', False),
                    'binding_preserved': bool(board.get('binding')),
                    'pushed': False,
                }
            if state['phase'] != 'APPROVED':
                raise BridgeError('Only APPROVED rounds can be integrated')
            checkpoint_sha = state.get('checkpoint')
            if not checkpoint_sha:
                raise BridgeError('Approved round is missing checkpoint SHA')
            ref_sha = git(self.repo, 'rev-parse', '--verify', 'refs/ai-loop/checkpoints/' + run_id, check=False).strip()
            if not ref_sha or ref_sha != checkpoint_sha:
                raise BridgeError('Checkpoint ref does not match approved run state')
            changes, violations = self.inspect_changes(state)
            if violations or self.working_fingerprint(state) != state.get('verified_fingerprint'):
                raise BridgeError('Worktree changed after verification; refusing to integrate stale checkpoint')
            diff_files = git(self.repo, 'diff-tree', '--no-commit-id', '--name-only', '-r',
                             state['base_head'], checkpoint_sha).strip()
            if not diff_files:
                raise BridgeError('Approved checkpoint has no code changes to integrate')
            branch_name = git(self.repo, 'symbolic-ref', '--short', 'HEAD', check=False).strip()
            if not branch_name:
                raise BridgeError('Controller repository must be on a named branch before integration')
            git_dir = Path(git(self.repo, 'rev-parse', '--path-format=absolute', '--git-dir').strip())
            for marker in ('CHERRY_PICK_HEAD', 'MERGE_HEAD', 'REBASE_HEAD'):
                if (git_dir / marker).exists():
                    raise BridgeError(f'Controller repository has unfinished Git operation: {marker}')
            if git(self.repo, 'status', '--porcelain', '--untracked-files=all').strip():
                raise BridgeError('Controller repository working tree must be clean before integration')
            try:
                git(self.repo, 'cherry-pick', checkpoint_sha)
            except BridgeError as exc:
                git(self.repo, 'cherry-pick', '--abort', check=False)
                raise BridgeError('Cherry-pick conflict or failure; rolled back cleanly: ' + str(exc)) from exc
            integrated_commit = git(self.repo, 'rev-parse', 'HEAD').strip()
            did_reset = False
            binding_preserved = bool(board.get('binding'))
            if reset_worktree:
                worktree = self._assert_linked_worktree(state['worktree'])
                wt_branch = 'ai-loop/' + worktree.name
                untracked = git_paths(worktree, 'ls-files', '--others', '--exclude-standard', '-z')
                change_set = {p.casefold() for p in changes}
                git(worktree, 'reset', '--hard', state['base_head'])
                for rel in untracked:
                    if rel.casefold() in change_set:
                        target = worktree / rel
                        no_links(target, worktree)
                        if target.is_file():
                            target.unlink()
                if git(worktree, 'status', '--porcelain', '--untracked-files=all').strip():
                    raise BridgeError('Worktree still dirty after integration reset; inspect manually')
                git(worktree, 'checkout', '-B', wt_branch, integrated_commit)
                for sub in ('runs', 'requests'):
                    sub_dir = worktree / '.ai-loop' / sub
                    if sub_dir.exists():
                        no_links(sub_dir, worktree)
                        shutil.rmtree(sub_dir)
                state_file = worktree / '.ai-loop' / 'STATE.md'
                template = self.repo / 'tools' / 'ai_loop' / 'templates' / 'STATE.md'
                if not state_file.exists() and template.exists():
                    atomic_text(state_file, template.read_text(encoding='utf-8'))
                binding = board.get('binding')
                if not preserve_binding and binding and canonical_path(binding['worktree']) == canonical_path(worktree):
                    board['binding'] = None
                    binding_preserved = False
                if board.get('handoff_worktree') and canonical_path(board['handoff_worktree']) == canonical_path(worktree):
                    board['handoff_worktree'] = None
                did_reset = True
            state['integrated_commit'] = integrated_commit
            state['integrated_branch'] = branch_name
            state['integrated_at'] = time.time()
            state['integrated_reset'] = did_reset
            self.save_run(state)
            atomic_json(self.board_path, board)
        return {
            'integrated': True,
            'already_integrated': False,
            'run_id': run_id,
            'checkpoint': checkpoint_sha,
            'branch': branch_name,
            'commit': integrated_commit,
            'worktree_reset': did_reset,
            'binding_preserved': binding_preserved,
            'pushed': False,
            'message_zh': f'已将审查通过的改动合入 {branch_name}（{integrated_commit[:7]}），未执行 git push。',
        }

    def run_path(self, run_id):
        try:
            run_id = str(uuid.UUID(run_id))
        except (ValueError, TypeError) as exc:
            raise BridgeError('Invalid run_id') from exc
        return self.home / 'runs' / run_id / 'state.json'

    def get_run(self, run_id):
        path = self.run_path(run_id)
        no_links(path, self.repo)
        if not path.exists():
            raise BridgeError('Unknown run_id')
        return read_json(path)

    def save_run(self, state):
        state['updated_at'] = time.time()
        atomic_json(self.run_path(state['run_id']), state)

    def trusted_hashes(self):
        files = list(SOURCE.glob('*.py')) + [self.policy_path]
        return {str(p): digest(p) for p in files if p.is_file()}

    def resolve_task_path(self, raw_path, binding):
        raw = Path(raw_path)
        if '..' in raw.parts:
            raise BridgeError('Parent traversal is forbidden')
        worktrees_root = self.home / 'worktrees'
        wt_requests = (Path(binding['worktree']) / '.ai-loop' / 'requests') if binding else None
        in_ctrl_ailoop = lambda p: below(p, self.home) and not below(p, worktrees_root)
        if raw.is_absolute():
            if in_ctrl_ailoop(raw):
                no_links(raw, self.home)
                return raw
            if wt_requests and below(raw, wt_requests):
                no_links(raw, wt_requests)
                return raw
            raise BridgeError('Task must be under controller .ai-loop or bound worktree .ai-loop/requests')
        cand_ctrl = self.repo / raw
        cand_wt = (Path(binding['worktree']) / raw) if binding else None
        if in_ctrl_ailoop(cand_ctrl) and cand_ctrl.exists():
            no_links(cand_ctrl, self.home)
            return cand_ctrl
        if cand_wt and wt_requests and below(cand_wt, wt_requests) and cand_wt.exists():
            no_links(cand_wt, wt_requests)
            return cand_wt
        if in_ctrl_ailoop(cand_ctrl):
            no_links(cand_ctrl, self.home)
            return cand_ctrl
        if cand_wt and wt_requests and below(cand_wt, wt_requests):
            no_links(cand_wt, wt_requests)
            return cand_wt
        raise BridgeError('Task must be under controller .ai-loop or bound worktree .ai-loop/requests')

    def dispatch(self, task_path, round, session_id):
        if type(round) is not int or not 1 <= round <= 3:
            raise BridgeError('round must be 1, 2, or 3')
        session_id = normalize_session_id(session_id)
        policy = self.policy()
        with self.lock():
            board = self.board()
            binding = board['binding']
            resolved_task = self.resolve_task_path(task_path, binding)
            if resolved_task.suffix != '.md' or resolved_task.stat().st_size > 65536:
                raise BridgeError('Task must be a Markdown file <= 64 KiB under controller .ai-loop or bound worktree .ai-loop/requests')
            text = resolved_task.read_text(encoding='utf-8')
            header = re.match(r'\s*```json\s*\n(.*?)\n```', text, re.DOTALL)
            if not header:
                raise BridgeError('Task must start with a fenced JSON manifest')
            try:
                task = json.loads(header.group(1))
            except json.JSONDecodeError as exc:
                raise BridgeError('Invalid task JSON') from exc
            expected = {'task_id', 'mode', 'allow_paths', 'deny_paths', 'test_ids', 'skills'}
            if not isinstance(task, dict) or set(task) != expected:
                raise BridgeError('Task fields must be exactly: ' + ', '.join(sorted(expected)))
            if not isinstance(task['task_id'], str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', task['task_id']):
                raise BridgeError('Invalid task_id')
            if task['mode'] not in ('code', 'smoke'):
                raise BridgeError('mode must be code or smoke')
            for key in ('allow_paths', 'deny_paths', 'test_ids', 'skills'):
                if not isinstance(task[key], list) or not all(isinstance(v, str) for v in task[key]):
                    raise BridgeError(f'{key} must be a string list')
            if task['mode'] == 'code' and not task['allow_paths']:
                raise BridgeError('Code tasks require an explicit allowlist')
            task['allow_paths'] = [normalized_rule(p) for p in task['allow_paths']]
            task['deny_paths'] = [normalized_rule(p) for p in task['deny_paths']]
            if not task['test_ids'] or any(t not in policy['tests'] for t in task['test_ids']):
                raise BridgeError('test_ids must contain only trusted policy test IDs')
            for skill in task['skills']:
                if not re.fullmatch(r'\$[\w:-]+', skill):
                    raise BridgeError('Skills must be explicit $skill-name references')
            request_hash = hashlib.sha256(text.encode('utf-8')).hexdigest()
            key = f"{task['task_id']}:{round}"
            if key in board['rounds']:
                old = self.get_run(board['rounds'][key])
                if old['request_sha256'] != request_hash or old['session_id'] != session_id:
                    raise BridgeError('Idempotency key reused with different task/session')
                return self.public(old)
            if board['paused'] or board['halted'] or board['active']:
                raise BridgeError('Controller is paused, halted, or has a round awaiting review')
            if not binding or session_id != binding['session_id']:
                raise BridgeError('Session does not match the human binding')
            if binding.get('verify_session'):
                verify_session_metadata(Path(binding['codex_home']), session_id, binding['worktree'])
            if round > 1:
                prev_id = board['rounds'].get(f"{task['task_id']}:{round - 1}")
                if not prev_id or self.get_run(prev_id)['phase'] != 'RETRY':
                    raise BridgeError('Previous round requires an explicit retry review')
            elif any(k.startswith(task['task_id'] + ':') for k in board['rounds']):
                raise BridgeError('Task already has history')
            worktree = Path(binding['worktree'])
            state_file = worktree / '.ai-loop' / 'STATE.md'
            if not state_file.is_file():
                raise BridgeError('Execution worktree needs .ai-loop/STATE.md before dispatch')
            no_links(state_file, worktree)
            if len(state_file.read_text(encoding='utf-8').splitlines()) > 200:
                raise BridgeError('STATE.md exceeds the 200-line handoff limit')
            dirty = bool(git(worktree, 'status', '--porcelain', '--untracked-files=all').strip())
            handoff_ready = bool(board.get('handoff_worktree') and
                                 canonical_path(board['handoff_worktree']) == canonical_path(worktree))
            if dirty and round == 1 and not handoff_ready:
                raise BridgeError('First round requires a clean worktree')
            run_id = str(uuid.uuid4())
            output = worktree / '.ai-loop' / 'runs' / run_id
            no_links(output, worktree)
            output.mkdir(parents=True)
            base = git(worktree, 'rev-parse', 'HEAD').strip()
            tracked = git_paths(worktree, 'ls-files', '-z')
            previous = self.get_run(prev_id) if round > 1 else None
            protected_tests = previous['protected_tests'] if previous else {
                p: digest(worktree / p) for p in tracked if existing_test(p)}
            state = {**task, 'run_id': run_id, 'round': round, 'session_id': session_id,
                     'request_sha256': request_hash, 'worktree': str(worktree),
                     'output_dir': str(output), 'base_head': previous['base_head'] if previous else base,
                     'protected_tests': protected_tests, 'trusted_hashes': self.trusted_hashes(),
                     'phase': 'DISPATCHING', 'reason': '', 'tests': [], 'created_at': time.time(),
                     'deadline': time.time() + policy.get('task_timeout_seconds', 1800),
                     'usage': {'codex': {'tokens': None, 'cost': None, 'source': 'unavailable'},
                               'antigravity': {'tokens': None, 'cost': None, 'source': 'unavailable'}}}
            state['dispatch_fingerprint'] = self.working_fingerprint(state)
            protocol = self.protocol(state)
            target = output / f'round-{round}-task.md'
            atomic_text(target, text + '\n\n' + protocol)
            state['task_sha256'] = digest(target)
            state['ignored_baseline'] = self.ignored_files(state)
            # Trusted copies survive accidental/hostile edits of the execution folder.
            run_dir = self.run_path(run_id).parent
            atomic_text(run_dir / f'round-{round}-task.md', target.read_text(encoding='utf-8'))
            self.save_run(state)
            board['rounds'][key] = run_id
            board['active'] = run_id
            board['handoff_worktree'] = None
            atomic_json(self.board_path, board)
        self.launch(run_id, 'dispatch')
        return self.public(self.get_run(run_id))

    def protocol(self, state):
        n = state['round']
        return f'''## 固定完工协议（必须执行）
- 你的执行目录必须是 `{state['worktree']}`。只修改清单授权范围；smoke 不修改任何受 Git 管理的文件。
- 先读取此目录 AGENTS.md 和 .ai-loop/STATE.md；按需显式调用任务中的 $技能名。
- 不自行 commit、push、merge、修改桥接/策略/规则、既有测试、删除文件或运行任意验收命令。
- 这是桌面执行任务；在当前桌面会话中完成，不要启动另一个 CLI agent。
- 将工作摘要写到本任务旁 `round-{n}-result.md`（UTF-8）。遇到阻塞也写摘要，明确标为 BLOCKED。
- 最后计算本任务文件和摘要的 SHA-256，写 `round-{n}.done` JSON；先写临时文件再原子替换。
- JSON 字段：run_id="{state['run_id']}"，round={n}，session_id="{state['session_id']}"，
  worktree="{state['worktree']}"，task_sha256=本任务 64 位 SHA-256，result_sha256=摘要 64 位 SHA-256（大小写均可）。
- .done 只表示交回控制权，不表示测试通过。写完后停止修改，等待审查端决定。
'''

    def launch(self, run_id, operation):
        token = str(uuid.uuid4())
        with self.lock():
            state = self.get_run(run_id)
            timeout = 60
            if operation == 'verify':
                policy = self.policy()
                timeout = 120 + sum(policy['tests'][t].get('timeout_seconds', 300) for t in state['test_ids'])
            state.update(worker_token=token, worker_pid=None, worker_started_at=time.time(),
                         worker_deadline=time.time() + timeout, worker_operation=operation)
            self.save_run(state)
        log_path = self.run_path(run_id).parent / (operation + '-worker.log')
        flags = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == 'nt' else 0
        try:
            with log_path.open('ab') as log:
                process = subprocess.Popen([sys.executable, '-X', 'utf8', '-B', str(SOURCE / 'worker.py'),
                                            '--repo', str(self.repo), '--run-id', run_id,
                                            '--operation', operation, '--token', token],
                                           cwd=self.repo, env=utf8_env(), stdin=subprocess.DEVNULL,
                                           stdout=log, stderr=log, shell=False, creationflags=flags,
                                           start_new_session=os.name != 'nt')
        except OSError as exc:
            self.finalize(state, 'HALTED', 'worker spawn failure: ' + str(exc), [], [str(exc)], '')
            return
        with self.lock():
            state = self.get_run(run_id)
            if state.get('worker_token') == token:
                state['worker_pid'] = process.pid
                self.save_run(state)
        self._children.append(process)
        threading.Thread(target=process.wait, daemon=True).start()

    def validate_done(self, state):
        if time.time() > state['deadline'] and not state.get('received_at'):
            raise BridgeError('Completion deadline expired before trusted receipt')
        output = Path(state['output_dir'])
        n = state['round']
        done = output / f'round-{n}.done'
        result = output / f'round-{n}-result.md'
        task = output / f'round-{n}-task.md'
        if not done.exists():
            return False
        for path in (done, result, task):
            no_links(path, Path(state['worktree']))
            if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
                raise BridgeError('Completion artifact missing or oversized')
        data = read_json(done)
        fields = {'run_id', 'round', 'session_id', 'task_sha256', 'result_sha256', 'worktree'}
        if not isinstance(data, dict) or set(data) != fields:
            raise BridgeError('Invalid .done fields')
        for key in ('run_id', 'round', 'session_id'):
            if type(data[key]) is not type(state[key]) or data[key] != state[key]:
                raise BridgeError(f'Completion {key} mismatch')
        for key in ('task_sha256', 'result_sha256'):
            if type(data[key]) is not str or not re.fullmatch(r'[0-9a-fA-F]{64}', data[key]):
                raise BridgeError(f'Completion {key} must be a 64-character hex SHA-256')
        if data['task_sha256'].lower() != state['task_sha256']:
            raise BridgeError('Completion task_sha256 mismatch')
        if Path(data['worktree']).resolve() != Path(state['worktree']).resolve():
            raise BridgeError('Completion worktree mismatch')
        if digest(task) != state['task_sha256'] or digest(result) != data['result_sha256'].lower():
            raise BridgeError('Completion artifact hash mismatch')
        return True

    def public(self, state):
        keys = ('run_id', 'round', 'task_id', 'phase', 'reason', 'worktree', 'output_dir',
                'delivery_note', 'tests', 'checkpoint', 'worker_pid', 'usage', 'changes', 'violations')
        payload = {k: state[k] for k in keys if k in state}
        now = time.time()
        if 'created_at' in state:
            payload['elapsed_seconds'] = round(max(0.0, now - state['created_at']), 1)
        if 'deadline' in state and state.get('phase') in ('DISPATCHING', 'WAITING'):
            payload['remaining_seconds'] = round(max(0.0, state['deadline'] - now), 1)
        note = state.get('delivery_note') or ''
        if state.get('phase') == 'WAITING' and 'could not resume thread' in note.casefold():
            payload['waiting_hint'] = (
                'Message queued, but CLI could not resume desktop thread; '
                'check Codex desktop for approval prompts or activate the target thread.'
            )
        return payload

    def poll(self, run_id):
        abort = False
        ready_notify = None
        with self.lock():
            state = self.get_run(run_id)
            if state['phase'] == 'WAITING':
                done_path = Path(state['output_dir']) / f"round-{state['round']}.done"
                if not done_path.exists() and time.time() > state['deadline']:
                    note = state.get('delivery_note') or ''
                    if 'could not resume thread' in note.casefold():
                        timeout_reason = (
                            'Desktop timeout (queue could not auto-resume thread; '
                            'inspect approval prompts or activate thread in Codex desktop, and use Stop before recovery)'
                        )
                    else:
                        timeout_reason = 'Desktop timeout: inspect approval prompts and use Stop before recovery'
                    state.update(phase='FINALIZING', reason=timeout_reason)
                    self.save_run(state)
                    board = self.board()
                    board['halted'] = True
                    atomic_json(self.board_path, board)
                    abort = True
                else:
                    try:
                        if self.validate_done(state):
                            state['phase'] = 'READY'
                            state['received_at'] = time.time()
                            self.save_run(state)
                            ready_notify = (state['task_id'], state['round'])
                    except (BridgeError, ValueError, OSError) as exc:
                        state.update(phase='FINALIZING', reason='Invalid completion signal: ' + str(exc))
                        self.save_run(state)
                        board = self.board()
                        board['halted'] = True
                        atomic_json(self.board_path, board)
                        abort = True
            if not abort and state['phase'] in ('DISPATCHING', 'VERIFYING', 'FINALIZING'):
                age = time.time() - state.get('worker_started_at', time.time())
                dead = age > 2 and not process_alive(state.get('worker_pid'))
                expired = time.time() > state.get('worker_deadline', float('inf'))
                if dead or expired:
                    state.update(phase='FINALIZING', reason='Background worker expired or exited unexpectedly')
                    self.save_run(state)
                    board = self.board()
                    board['halted'] = True
                    atomic_json(self.board_path, board)
                    abort = True
        if abort:
            self.launch(run_id, 'abort')
        if ready_notify is not None:
            task_id, rnd = ready_notify
            notify_event(self._safe_policy(), 'DualLoop：Codex 已交卷',
                         f'{task_id} 第 {rnd} 轮已提交 .done，等待宿主验收。', level='info')
        return self.public(self.get_run(run_id))

    def wait(self, run_id, seconds=10):
        if type(seconds) not in (int, float) or not 0 <= seconds <= 15:
            raise BridgeError('wait seconds must be between 0 and 15')
        deadline = time.monotonic() + seconds
        while True:
            state = self.poll(run_id)
            if state['phase'] not in ('DISPATCHING', 'WAITING', 'VERIFYING', 'FINALIZING') or time.monotonic() >= deadline:
                return state
            time.sleep(min(.2, max(0, deadline - time.monotonic())))

    def verify_and_report(self, run_id):
        with self.lock():
            state = self.get_run(run_id)
            if state['phase'] in TERMINAL or state['phase'] in ('VERIFYING', 'FINALIZING'):
                return self.public(state)
            if state['phase'] not in ('WAITING', 'READY') or not self.validate_done(state):
                raise BridgeError('No valid completion signal yet')
            state['phase'] = 'VERIFYING'
            state['received_at'] = state.get('received_at') or time.time()
            self.save_run(state)
        self.launch(run_id, 'verify')
        return self.public(self.get_run(run_id))

    def inspect_changes(self, state):
        worktree = Path(state['worktree'])
        staged = set(git_paths(worktree, 'diff', '--cached', '--name-only', '-z', '--no-renames', state['base_head'], '--'))
        changes = sorted(set(git_paths(worktree, 'diff', '--name-only', '-z', '--no-renames', state['base_head'], '--')) | staged |
                         set(git_paths(worktree, 'diff', '--name-only', '-z', '--no-renames', '--')) |
                         set(git_paths(worktree, 'ls-files', '--others', '--exclude-standard', '-z')))
        violations = []
        if git(worktree, 'rev-parse', 'HEAD').strip() != state['base_head']:
            violations.append('HEAD changed outside trusted controller')
        for name, expected in state['trusted_hashes'].items():
            if not Path(name).is_file() or digest(name) != expected:
                violations.append('trusted host file changed: ' + name)
        for name, expected in state['protected_tests'].items():
            path = worktree / name
            if not path.is_file() or digest(path) != expected or name in staged:
                violations.append('existing test changed: ' + name)
        ignored = self.ignored_files(state)
        for name in set(ignored) | set(state.get('ignored_baseline', {})):
            if ignored.get(name) != state.get('ignored_baseline', {}).get(name):
                violations.append('ignored file changed outside this round protocol: ' + name)
        for name in changes:
            path = worktree / name
            try:
                no_links(path, worktree)
            except BridgeError as exc:
                violations.append(str(exc))
            if state['mode'] == 'smoke':
                violations.append('smoke must leave zero tracked/untracked changes: ' + name)
            elif not any(matches(name, r) for r in state['allow_paths']):
                violations.append('outside allowlist: ' + name)
            if any(matches(name, r.casefold()) for r in PROTECTED) or any(matches(name, r) for r in state['deny_paths']):
                violations.append('protected/denied path: ' + name)
            if not path.exists():
                violations.append('deletion requires human intervention: ' + name)
        task = Path(state['output_dir']) / f"round-{state['round']}-task.md"
        if not task.is_file() or digest(task) != state['task_sha256']:
            violations.append('execution task changed')
        return changes, violations

    def ignored_files(self, state):
        root = Path(state['worktree'])
        ailoop_root = root / '.ai-loop'
        if not ailoop_root.exists():
            return {}
        output = Path(state['output_dir'])
        n = state['round']
        result = {}
        for name in git_paths(root, 'ls-files', '--others', '--ignored', '--exclude-standard', '-z', '--', '.ai-loop'):
            path = root / name
            if not below(path, ailoop_root):
                continue
            if path.parent == output and (path.name in (f'round-{n}-result.md', f'round-{n}.done',
                    f'round-{n}-test.log', f'round-{n}-diff.patch', f'round-{n}-report.md') or
                    re.fullmatch(rf'round-{n}(?:-result\.md|\.done)(?:\.[0-9a-f-]+)?\.tmp', path.name)):
                continue
            no_links(path, root)
            if path.is_file():
                result[name] = digest(path)
        return result

    def checkpoint(self, state, changes, violations):
        """Private ref + separate index: never alter user index, branch, or unsafe files."""
        index = self.run_path(state['run_id']).parent / 'checkpoint.index'
        env = {'GIT_INDEX_FILE': str(index)}
        worktree = Path(state['worktree'])
        git(worktree, 'read-tree', state['base_head'], env=env)
        safe_changes = [] if violations else changes
        if safe_changes:
            git(worktree, 'add', '--', *safe_changes, env=env)
        patch = git(worktree, 'diff', '--cached', '--binary', '--no-ext-diff', '--no-textconv',
                    state['base_head'], '--', env=env)
        if violations:
            patch = git(worktree, 'diff', '--binary', '--no-ext-diff', '--no-textconv', state['base_head'], '--')
            patch += '\n# Untracked paths (not committed on a violation):\n' + '\n'.join(changes) + '\n'
        tree = git(worktree, 'write-tree', env=env).strip()
        commit = git(worktree, 'commit-tree', tree, '-p', state['base_head'], '-m',
                     f"ai-loop checkpoint {state['run_id']} round {state['round']}").strip()
        git(worktree, 'update-ref', 'refs/ai-loop/checkpoints/' + state['run_id'], commit)
        return commit, patch

    def working_fingerprint(self, state):
        """Pin the exact source bytes tested, not merely a list of changed names."""
        worktree = Path(state['worktree'])
        hasher = hashlib.sha256()
        hasher.update(git(worktree, 'diff', '--binary', '--no-ext-diff', '--no-textconv',
                          state['base_head'], '--').encode('utf-8'))
        hasher.update(git(worktree, 'diff', '--cached', '--binary', '--no-ext-diff', '--no-textconv',
                          state['base_head'], '--').encode('utf-8'))
        for name in sorted(git_paths(worktree, 'ls-files', '--others', '--exclude-standard', '-z')):
            no_links(worktree / name, worktree)
            hasher.update(name.encode('utf-8') + b'\0')
            hasher.update((worktree / name).read_bytes())
        return hasher.hexdigest()

    def finalize(self, state, phase, reason, changes, violations, test_log):
        current = self.get_run(state['run_id'])
        if current.get('worker_token') != state.get('worker_token'):
            return
        state.update(phase=phase, reason=reason, changes=changes, violations=violations)
        try:
            state['checkpoint'], patch = self.checkpoint(state, changes, violations)
        except (BridgeError, OSError) as exc:
            state.update(phase='HALTED', reason=reason + '; checkpoint failed: ' + str(exc))
            patch = '# Checkpoint unavailable; preserve this worktree for manual inspection.\n'
        n = state['round']
        output = Path(state['output_dir'])
        result = output / f'round-{n}-result.md'
        try:
            no_links(result, Path(state['worktree']))
            if result.stat().st_size > 2 * 1024 * 1024:
                raise BridgeError('Executor result exceeds limit')
            summary = result.read_text(encoding='utf-8')
        except (OSError, ValueError, BridgeError) as exc:
            summary = 'No safe executor summary available: ' + str(exc) + '\nController: ' + state['reason'] + '\n'
        fingerprint_text = '\n'.join([reason, *[str(t['exit_code']) + ':' + t.get('tail', '') for t in state['tests'] if t['exit_code'] != 0 or t['timed_out']]])
        fingerprint_text = re.sub(r'\b[0-9a-f]{8}-[0-9a-f-]{27,}\b|\b\d+(?:\.\d+)?\b', '<value>', fingerprint_text.casefold())
        state['failure_text'] = fingerprint_text[-8192:] if state['phase'] != 'PASSED' else ''
        with self.lock():
            board = self.board()
            if state['phase'] == 'FAILED':
                previous_id = board['rounds'].get(f"{state['task_id']}:{n - 1}")
                previous = self.get_run(previous_id) if previous_id else {}
                old_error = previous.get('failure_text', '')
                repeated = bool(old_error and difflib.SequenceMatcher(None, old_error, state['failure_text']).ratio() >= .90)
                if n >= 3 or repeated:
                    state.update(phase='HALTED', reason='repeated failure' if repeated else 'three rounds exhausted')
        canonical = self.run_path(state['run_id']).parent
        summary_limit = 16000
        inline_summary = summary.strip()
        if not inline_summary:
            inline_summary = '- empty'
        elif len(inline_summary) > summary_limit:
            inline_summary = (inline_summary[:summary_limit] +
                              f"\n\n[Truncated in report; see full summary: {canonical / f'round-{n}-result.md'}]")
        report = f"# Round {n} report\n\nRun: `{state['run_id']}`\n\nStatus: **{state['phase']}**\n\n{state['reason']}\n\n"
        report += f"Checkpoint: `{state.get('checkpoint', 'unavailable')}` (private ref; branch HEAD unchanged)\n\n"
        report += 'Changed files:\n' + ('\n'.join('- `' + p + '`' for p in changes) or '- none') + '\n\n'
        report += 'Violations:\n' + ('\n'.join('- ' + v for v in violations) or '- none') + '\n\n'
        report += 'Host tests:\n' + ('\n'.join(f"- {t['id']}: exit={t['exit_code']}, timeout={t['timed_out']}" for t in state['tests']) or '- not run') + '\n\n'
        report += 'Usage: Codex and Antigravity tracked separately; token/cost values unavailable unless supplied by a verified source.\n\n'
        report += '## Executor summary\n\n' + inline_summary + '\n'
        originals = [('result.md', summary), ('test.log', test_log), ('diff.patch', patch), ('report.md', report)]
        for suffix, content in originals:
            atomic_text(canonical / f'round-{n}-{suffix}', content)
        state['mirror_errors'] = []
        for suffix, content in originals:
            target = output / f'round-{n}-{suffix}'
            try:
                no_links(target, Path(state['worktree']))
                atomic_text(target, content)
            except (OSError, ValueError, BridgeError) as exc:
                state['mirror_errors'].append(str(exc))
        # Terminal status is published only after every artifact is durable.
        published = False
        with self.lock():
            board = self.board()
            if self.get_run(state['run_id']).get('worker_token') != state.get('worker_token'):
                return
            if state['phase'] == 'HALTED':
                board['halted'] = True
            self.save_run(state)
            atomic_json(self.board_path, board)
            published = True
        if published and state['phase'] in ('PASSED', 'FAILED', 'HALTED'):
            labels = {'PASSED': '宿主验收通过', 'FAILED': '宿主测试未通过', 'HALTED': '安全熔断'}
            level = 'error' if state['phase'] == 'HALTED' else 'info'
            notify_event(
                self._safe_policy(),
                f"DualLoop：{labels[state['phase']]}",
                f"{state['task_id']} 第 {n} 轮：{state['reason']}",
                level=level,
            )

    def review(self, run_id, decision, note=''):
        if decision not in ('approve', 'retry', 'halt') or not isinstance(note, str) or len(note) > 4000:
            raise BridgeError('Invalid review decision/note')
        with self.lock():
            state = self.get_run(run_id)
            board = self.board()
            if state['phase'] == 'APPROVED' and decision == 'approve':
                return self.public(state)
            if state['phase'] not in ('PASSED', 'FAILED', 'HALTED'):
                raise BridgeError('Wait for verification before review')
            if decision == 'approve' and state['phase'] != 'PASSED':
                raise BridgeError('Cannot approve failed verification')
            if decision == 'approve':
                _, violations = self.inspect_changes(state)
                if violations or self.working_fingerprint(state) != state.get('verified_fingerprint'):
                    raise BridgeError('Worktree changed after verification; cannot approve stale evidence')
            if decision == 'retry' and (state['phase'] == 'HALTED' or state['round'] >= 3):
                raise BridgeError('Circuit breaker requires human recovery')
            state['phase'] = {'approve': 'APPROVED', 'retry': 'RETRY', 'halt': 'HALTED'}[decision]
            state['review_note'] = note
            if decision == 'halt':
                board['halted'] = True
            else:
                board['active'] = None
            self.save_run(state)
            atomic_json(self.board_path, board)
        return self.public(state)

    def pause(self):
        with self.lock():
            board = self.board()
            board['paused'] = True
            atomic_json(self.board_path, board)
        return {'paused': True, 'instruction': 'Use the Codex desktop Stop button to interrupt current generation.'}

    def resume(self):
        with self.lock():
            board = self.board()
            if board['halted']:
                raise BridgeError('A safety halt cannot be cleared by MCP; inspect and recover manually')
            board['paused'] = False
            atomic_json(self.board_path, board)
        return {'paused': False}

    def status(self):
        board = self.board()
        binding = board['binding']
        current_hashes = self.trusted_hashes()
        stale_keys = [
            key for key in set(self._boot_hashes) | set(current_hashes)
            if self._boot_hashes.get(key) != current_hashes.get(key)
        ]
        stale_files = sorted({Path(key).name for key in stale_keys})
        stale_code = bool(stale_files)
        active_id = board['active']
        active_phase = None
        if active_id:
            try:
                active_phase = self.get_run(active_id).get('phase')
            except BridgeError:
                active_phase = 'UNKNOWN'
        if board['halted']:
            base_summary = '已触发安全熔断（HALTED）'
            next_action = '请先在 Codex 桌面点击停止并检查报告与工作区，再运行 worktree.ps1 -Action recover 恢复。'
        elif board['paused']:
            base_summary = '控制器已暂停（PAUSED）'
            next_action = '确认交接或换绑完成后，调用 resume（或 bind_session(..., resume=true)）恢复。'
        elif active_id:
            base_summary = f'存在活动轮次 {active_id[:8]}（{active_phase}）'
            next_action = '使用 wait/poll 跟踪当前轮次状态，完成后执行验收与审查。'
        elif not binding:
            base_summary = '尚未绑定 Codex 桌面会话（未绑定）'
            next_action = '先调用 ensure_worktree 建立固定工位，并在 Codex 新建空白聊天后贴入会话链接完成 bind_session。'
        else:
            slot = Path(binding['worktree']).name
            base_summary = f'已绑定 {slot} 工位，当前空闲，可派发新任务'
            next_action = '可直接编写任务单并调用 dispatch 派发下一子任务；如需换血可直接贴入新会话链接。'
        if stale_code:
            summary_zh = f'【底座代码已更新，请先在 Antigravity 刷新 MCP】{base_summary}'
            next_action = f'检测到变更文件（{", ".join(stale_files)}），请先刷新 MCP 再继续；随后：{next_action}'
        else:
            summary_zh = base_summary
        return {'paused': board['paused'], 'halted': board['halted'], 'active': active_id,
                'binding': {k: binding[k] for k in ('worktree', 'session_id', 'codex_home')} if binding else None,
                'rounds': board['rounds'],
                'stale_code': stale_code,
                'stale_files': stale_files,
                'summary_zh': summary_zh,
                'next_action_zh': next_action}
