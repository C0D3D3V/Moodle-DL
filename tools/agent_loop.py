"""Run Claude Code agents one after another, each working on one ticket from plan/STATUS.md.

Before an agent starts, the loop checks the account's usage. Above the thresholds it waits for the
window to reset. An agent that hits the limit mid-ticket is resumed after the reset instead of
restarted. After every agent the quality gate runs; a red tree gets one repair agent, and a second
red tree stops the loop.

    python3 tools/agent_loop.py                       # until no work is left
    python3 tools/agent_loop.py --ticket T-035 --max-agents 1
    python3 tools/agent_loop.py --dry-run             # print the first prompt and command only
    touch log/agents/STOP                             # stop after the running agent

Every run's raw event stream goes to log/agents/<time>-<n>.jsonl, a summary row to log/agents/runs.tsv.
"""

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LOG_DIR = REPO / 'log' / 'agents'
STOP_FILE = LOG_DIR / 'STOP'
LOCK_FILE = LOG_DIR / 'loop.lock'
RUNS_FILE = LOG_DIR / 'runs.tsv'

RESET_MARGIN_SECONDS = 120
USAGE_INFO_MAX_AGE_SECONDS = 15 * 60
FALLBACK_WAIT_SECONDS = 30 * 60
MAX_TRANSIENT_RETRIES = 3
LIMIT_TEXT = re.compile(r'usage limit|hit your limit|rate limit', re.IGNORECASE)

RESULT_SCHEMA = {
    'type': 'object',
    'properties': {
        'outcome': {'type': 'string', 'enum': ['done', 'partial', 'blocked', 'no_work']},
        'ticket': {'type': 'string'},
        'summary': {'type': 'string'},
        'tree_green': {'type': 'boolean'},
    },
    'required': ['outcome', 'ticket', 'summary', 'tree_green'],
}

UNATTENDED_RULES = """You run unattended: nobody answers questions. Decisions that docs/agents.md section 6 reserves for
the maintainer go into the ticket's "Questions for the maintainer" and into plan/STATUS.md; then continue
with everything that does not depend on them, or finish with outcome "blocked".
Never create a new ticket: work that fits the topic of the ticket is done in it, everything else is a
proposal under "Open questions for the maintainer" in plan/STATUS.md.
Git: follow AGENTS.md section 6 exactly (a branch per ticket from main, green commits `T-<n>: ...`, merge
into main with --no-ff when done; push only the ticket branch, never main; unfinished work stays
committed and pushed on its branch). No force push, no tags, no releases. End with a clean
working tree."""


def ticket_prompt(ticket: str | None) -> str:
    pick = (
        f'Work on ticket {ticket}.'
        if ticket
        else 'Take the next ticket from plan/STATUS.md that nobody is working on and whose dependencies are done.'
    )
    return f"""You are an autonomous agent working on Moodle-DL. Follow CLAUDE.md "Start every session here" and the
autonomous operation protocol in plan/execution-plan.md section 7.

{pick} Work on exactly one ticket, until its acceptance criteria and the Definition of Done
(docs/agents.md section 7) are met, or until you are blocked. Mark it in progress in the ticket and in
plan/STATUS.md when you start.

Before you finish: run the ticket-finish skill (.claude/skills/ticket-finish/SKILL.md): the full gate
`uv run python scripts/ci.py`, the ticket (status, decision, log), plan/STATUS.md, the public progress
docs and log/devlog.md, a review by a fresh subagent, and the merge.

{UNATTENDED_RULES}

Finish with the structured result: outcome "done", "partial" (progress made, ticket still open),
"blocked" (cannot continue without the maintainer) or "no_work" (no ticket can be started), the ticket
id, a two sentence summary, and whether `scripts/ci.py` passed at the end."""


def repair_prompt(problem: str, details: str) -> str:
    return f"""You are an autonomous agent working on Moodle-DL. Read CLAUDE.md and AGENTS.md.

After the previous agent: {problem}. Bring the checkout back to a green, clean state: `uv run python
scripts/ci.py` passes and `git status` shows no changes. Fix the cause on the branch where it is (on main:
create a branch `fix-gate-<date>` from main, fix, merge it back with --no-ff). Commit unfinished but green
work on its ticket branch. Do not delete or weaken tests, and do not revert finished work of other tickets
unless it cannot be fixed. Record what you did in log/devlog.md and in the affected ticket's log.

Details:
```
{details[-4000:]}
```

{UNATTENDED_RULES}

Finish with the structured result; use the affected ticket id or "repair" as ticket."""


RESUME_PROMPT = 'The usage limit has reset. Continue exactly where you stopped and finish the ticket.'


@dataclass
class UsageWindow:
    utilization: float
    resets_at: int


@dataclass
class Usage:
    status: str
    windows: dict[str, UsageWindow]
    seen_at: float

    @classmethod
    def from_rate_limit_info(cls, info: dict) -> 'Usage':
        windows = {}
        for name, window in (info.get('unifiedWindows') or {}).items():
            if isinstance(window, dict) and isinstance(window.get('resetsAt'), (int, float)):
                windows[name] = UsageWindow(float(window.get('utilization') or 0.0), int(window['resetsAt']))
        limit_type = info.get('rateLimitType')
        if limit_type and limit_type not in windows and isinstance(info.get('resetsAt'), (int, float)):
            windows[limit_type] = UsageWindow(1.0 if info.get('status') == 'rejected' else 0.0, int(info['resetsAt']))
        return cls(status=str(info.get('status', 'unknown')), windows=windows, seen_at=time.time())

    def is_fresh(self) -> bool:
        return time.time() - self.seen_at < USAGE_INFO_MAX_AGE_SECONDS

    def blocking_reset(self, thresholds: dict[str, float]) -> int | None:
        "The latest reset time among windows at or above their threshold, or None when an agent may start."
        blocked = [
            window.resets_at
            for name, window in self.windows.items()
            if name in thresholds and window.utilization >= thresholds[name]
        ]
        if self.status == 'rejected':
            blocked += [window.resets_at for window in self.windows.values()]
        return max(blocked) if blocked else None

    def describe(self) -> str:
        parts = [f'{name} {window.utilization:.0%}' for name, window in sorted(self.windows.items())]
        return f'{self.status}, ' + ', '.join(parts) if parts else self.status


@dataclass
class AgentRun:
    session_id: str
    log_path: Path
    exit_code: int = 0
    result: dict | None = None
    usage: Usage | None = None
    events: int = 0
    tool_counts: dict[str, int] = field(default_factory=dict)

    @property
    def structured(self) -> dict:
        output = (self.result or {}).get('structured_output')
        return output if isinstance(output, dict) else {}

    @property
    def hit_usage_limit(self) -> bool:
        if self.usage is not None and self.usage.status == 'rejected':
            return True
        if not self.result or not self.result.get('is_error'):
            return False
        return self.result.get('api_error_status') == 429 or bool(LIMIT_TEXT.search(str(self.result.get('result', ''))))

    @property
    def succeeded(self) -> bool:
        return self.result is not None and not self.result.get('is_error') and self.exit_code == 0


class Stopped(Exception):
    pass


class AgentLoop:
    def __init__(self, options: argparse.Namespace):
        self.options = options
        self.thresholds = {'five_hour': options.five_hour_limit, 'seven_day': options.seven_day_limit}
        self.usage: Usage | None = None
        self.agents_started = 0
        self.child: subprocess.Popen | None = None

    def claude_command(self, prompt: str, session_id: str, resume: bool) -> list[str]:
        command = [
            self.options.claude_bin,
            '-p',
            prompt,
            '--output-format',
            'stream-json',
            '--verbose',
            '--permission-mode',
            self.options.permission_mode,
            '--permission-prompts',
            'none',
            '--json-schema',
            json.dumps(RESULT_SCHEMA),
        ]
        command += ['--resume', session_id] if resume else ['--session-id', session_id]
        if self.options.model:
            command += ['--model', self.options.model]
        if self.options.effort:
            command += ['--effort', self.options.effort]
        return command

    def run(self) -> int:
        first_ticket = self.options.ticket
        while True:
            self.check_stop()
            if self.options.max_agents and self.agents_started >= self.options.max_agents:
                log(f'Reached --max-agents {self.options.max_agents}.')
                return 0
            self.wait_for_usage()
            run = self.run_agent(ticket_prompt(first_ticket), label=first_ticket or 'next')
            first_ticket = None
            outcome = run.structured.get('outcome')
            if outcome == 'no_work':
                log('The agent found no ticket to start. Done.')
                return 0
            if not self.checkout_is_healthy_or_repaired():
                return 1

    def run_agent(self, prompt: str, label: str) -> AgentRun:
        self.agents_started += 1
        session_id = str(uuid.uuid4())
        run = self.run_session(prompt, session_id, label, resume=False)
        transient_failures = 0
        while not run.succeeded:
            if run.hit_usage_limit:
                log('Usage limit reached mid ticket.')
                self.wait_until(self.reset_time_after_limit(run))
            else:
                transient_failures += 1
                if transient_failures > MAX_TRANSIENT_RETRIES:
                    log(f'Agent failed {transient_failures} times without a usage limit; see {run.log_path}.')
                    raise Stopped
                backoff = 60 * 2**transient_failures
                log(f'Agent ended with an error; retrying in {backoff // 60} min (see {run.log_path}).')
                self.sleep(backoff)
            run = self.run_session(RESUME_PROMPT, session_id, label, resume=True)
        return run

    def run_session(self, prompt: str, session_id: str, label: str, resume: bool) -> AgentRun:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        run = AgentRun(session_id=session_id, log_path=LOG_DIR / f'{stamp}-{self.agents_started:03d}.jsonl')
        command = self.claude_command(prompt, session_id, resume)
        verb = 'Resuming' if resume else 'Starting'
        log(f'{verb} agent {self.agents_started} ({label}), session {session_id}, log {run.log_path.name}')
        started = time.time()
        with run.log_path.open('w', encoding='utf-8') as raw_log:
            self.child = subprocess.Popen(
                command, cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1
            )
            for line in self.child.stdout:
                raw_log.write(line)
                self.handle_event(line, run)
            run.exit_code = self.child.wait()
            self.child = None
        if run.usage is not None:
            self.usage = run.usage
        self.record_run(run, label, resume, time.time() - started)
        return run

    def handle_event(self, line: str, run: AgentRun) -> None:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            if line.strip():
                log(f'  claude: {line.strip()[:200]}')
            return
        if not isinstance(event, dict):
            return
        run.events += 1
        kind = event.get('type')
        if kind == 'rate_limit_event' and isinstance(event.get('rate_limit_info'), dict):
            run.usage = Usage.from_rate_limit_info(event['rate_limit_info'])
        elif kind == 'result':
            run.result = event
            outcome = run.structured.get('outcome', 'error' if event.get('is_error') else '?')
            log(f'  result: {outcome}, {str(run.structured.get("summary") or event.get("result", ""))[:300]}')
        elif kind == 'assistant':
            for block in (event.get('message') or {}).get('content') or []:
                if not isinstance(block, dict):
                    continue
                if block.get('type') == 'tool_use':
                    name = str(block.get('name'))
                    run.tool_counts[name] = run.tool_counts.get(name, 0) + 1
                    if self.options.show_tools:
                        log(f'  tool: {name}')
                elif block.get('type') == 'text' and block.get('text', '').strip():
                    log(f'  agent: {block["text"].strip().splitlines()[0][:200]}')

    def checkout_is_healthy_or_repaired(self) -> bool:
        problem, details = checkout_problem()
        if problem is None:
            log(f'Gate green, working tree clean, on branch {current_branch()}.')
            return True
        log(f'After the agent: {problem}; starting a repair agent.')
        self.wait_for_usage()
        self.run_agent(repair_prompt(problem, details), label='repair')
        problem, _ = checkout_problem()
        if problem is None:
            log('Healthy again after the repair.')
            return True
        log(f'Still unhealthy after the repair agent ({problem}). Stopping; the checkout needs a human.')
        return False

    def wait_for_usage(self) -> None:
        if self.usage is None or not self.usage.is_fresh():
            self.usage = probe_usage(self.options.claude_bin)
        if self.usage is None:
            log('Could not read the usage; starting anyway.')
            return
        reset = self.usage.blocking_reset(self.thresholds)
        log(f'Usage: {self.usage.describe()}.')
        if reset is not None:
            log('Usage above the thresholds.')
            self.wait_until(reset + RESET_MARGIN_SECONDS)
            self.usage = None

    def reset_time_after_limit(self, run: AgentRun) -> int:
        usage = run.usage or self.usage
        if usage is not None and usage.windows:
            reset = usage.blocking_reset(self.thresholds) or max(w.resets_at for w in usage.windows.values())
            return reset + RESET_MARGIN_SECONDS
        return int(time.time()) + FALLBACK_WAIT_SECONDS

    def wait_until(self, timestamp: int) -> None:
        log(f'Waiting until {datetime.fromtimestamp(timestamp):%Y-%m-%d %H:%M}.')
        self.sleep(max(0, timestamp - int(time.time())))

    def sleep(self, seconds: float) -> None:
        "Sleeps in steps of at most a minute, so a STOP file is noticed while waiting."
        deadline = time.time() + seconds
        remaining = seconds
        while remaining > 0:
            self.check_stop()
            step = min(60.0, remaining)
            time.sleep(step)
            remaining = min(remaining - step, deadline - time.time())

    def check_stop(self) -> None:
        if STOP_FILE.exists():
            log(f'{shown(STOP_FILE)} found; stopping.')
            raise Stopped

    def record_run(self, run: AgentRun, label: str, resume: bool, seconds: float) -> None:
        new_file = not RUNS_FILE.exists()
        with RUNS_FILE.open('a', encoding='utf-8') as runs:
            if new_file:
                runs.write('time\tagent\tlabel\tresumed\tsession\toutcome\tticket\tminutes\tcost_usd\tusage\tsummary\n')
            result = run.result or {}
            row = [
                datetime.now().isoformat(timespec='seconds'),
                str(self.agents_started),
                label,
                'yes' if resume else 'no',
                run.session_id,
                str(run.structured.get('outcome') or ('limit' if run.hit_usage_limit else 'error')),
                str(run.structured.get('ticket', '')),
                f'{seconds / 60:.1f}',
                f'{result.get("total_cost_usd", 0):.2f}',
                run.usage.describe() if run.usage else '',
                str(run.structured.get('summary', '')).replace('\t', ' ').replace('\n', ' '),
            ]
            runs.write('\t'.join(row) + '\n')

    def interrupt_child(self) -> None:
        if self.child is not None and self.child.poll() is None:
            self.child.send_signal(signal.SIGINT)
            try:
                self.child.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.child.kill()


def probe_usage(claude_bin: str) -> Usage | None:
    "One minimal request, only to read the current rate limit windows."
    command = [
        claude_bin,
        '-p',
        'Reply with ok.',
        '--output-format',
        'stream-json',
        '--verbose',
        '--tools',
        '',
        '--model',
        'haiku',
        '--system-prompt',
        'Reply with ok.',
        '--no-session-persistence',
    ]
    try:
        output = subprocess.run(command, cwd=REPO, capture_output=True, text=True, timeout=180, check=False).stdout
    except (OSError, subprocess.TimeoutExpired) as error:
        log(f'Usage probe failed: {error}')
        return None
    usage = None
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get('type') == 'rate_limit_event':
            usage = Usage.from_rate_limit_info(event.get('rate_limit_info') or {})
    return usage


def run_gate() -> tuple[bool, str]:
    log('Running the quality gate (scripts/ci.py).')
    result = subprocess.run(
        ['uv', 'run', 'python', 'scripts/ci.py'], cwd=REPO, capture_output=True, text=True, check=False
    )
    return result.returncode == 0, result.stdout + result.stderr


def uncommitted_changes() -> str:
    result = subprocess.run(
        ['git', 'status', '--porcelain', '--untracked-files=normal'],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip()


def checkout_problem() -> tuple[str | None, str]:
    "None when the gate is green and the working tree is clean, else a short problem and its details."
    changes = uncommitted_changes()
    if changes:
        return 'the working tree has uncommitted changes', changes
    green, output = run_gate()
    if not green:
        return 'the quality gate is red', output
    return None, ''


def current_branch() -> str:
    result = subprocess.run(['git', 'branch', '--show-current'], cwd=REPO, capture_output=True, text=True, check=False)
    return result.stdout.strip()


def shown(path: Path) -> str:
    return str(path.relative_to(REPO)) if path.is_relative_to(REPO) else str(path)


def log(message: str) -> None:
    print(f'{datetime.now():%H:%M:%S} {message}', flush=True)


def acquire_lock() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if LOCK_FILE.exists():
        pid = LOCK_FILE.read_text(encoding='utf-8').strip()
        if pid.isdigit() and Path(f'/proc/{pid}').exists():
            raise SystemExit(f'Another agent loop runs in this checkout (pid {pid}).')
    LOCK_FILE.write_text(str(os.getpid()), encoding='utf-8')


def parse_options(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--ticket', help='ticket id for the first agent; later agents pick from plan/STATUS.md')
    parser.add_argument('--max-agents', type=int, default=0, help='stop after this many agents (0: no limit)')
    parser.add_argument(
        '--five-hour-limit',
        type=float,
        default=0.85,
        help='do not start a new agent above this utilization of the 5 hour window (default 0.85)',
    )
    parser.add_argument(
        '--seven-day-limit',
        type=float,
        default=0.95,
        help='do not start a new agent above this utilization of the 7 day window (default 0.95)',
    )
    parser.add_argument('--permission-mode', default='auto', help='claude --permission-mode (default auto)')
    parser.add_argument('--model', help='claude --model, for example opus')
    parser.add_argument('--effort', help='claude --effort: low, medium, high, xhigh, max')
    parser.add_argument('--show-tools', action='store_true', help='print every tool call of the agents')
    parser.add_argument('--claude-bin', default='claude', help='path of the claude executable')
    parser.add_argument('--dry-run', action='store_true', help='print the first prompt and command, run nothing')
    options = parser.parse_args(argv)
    for name in ('five_hour_limit', 'seven_day_limit'):
        if not 0.0 < getattr(options, name) <= 1.0:
            parser.error(f'--{name.replace("_", "-")} must be between 0 and 1')
    return options


def main(argv: list[str]) -> int:
    options = parse_options(argv)
    loop = AgentLoop(options)
    if options.dry_run:
        prompt = ticket_prompt(options.ticket)
        print(prompt, '\n')
        print(' '.join(loop.claude_command('<prompt>', '<session-id>', resume=False)))
        return 0
    changes = uncommitted_changes()
    if changes:
        log('The working tree has uncommitted changes. Commit or stash them first; agents branch from main.')
        print(changes)
        return 2
    acquire_lock()
    if STOP_FILE.exists():
        STOP_FILE.unlink()
        log(f'Removed an old {shown(STOP_FILE)} from a previous loop.')
    try:
        return loop.run()
    except Stopped:
        return 0
    except KeyboardInterrupt:
        log('Interrupted; stopping the running agent.')
        loop.interrupt_child()
        return 130
    finally:
        LOCK_FILE.unlink(missing_ok=True)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
