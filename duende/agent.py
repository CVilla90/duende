"""The loop.

agent.py owns turn management: dispatch tool calls, feed errors back as
repair opportunities, enforce budgets, and account tokens. It knows nothing
about rendering (cli.py) or serving (llm.py) — see ARCHITECTURE.md §3.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from .clipboard import attach_images
from .config import Config
from .context import ContextManager
from .llm import ChatBackend, ChatReply
from .permissions import PermissionDecision, PermissionRequest
from .prompts import build_system_prompt
from .trace import Tracer, args_digest
from . import paralysis
from . import tools as toolbox
from . import variants


class UI(Protocol):
    def on_request_start(self) -> None: ...
    def on_thinking(self, piece: str) -> None: ...
    def on_content(self, piece: str) -> None: ...
    def on_tool_start(self, name: str, args: dict[str, Any]) -> None: ...
    def on_tool_progress(self, line: str) -> None: ...
    def on_tool_result(self, name: str, result: str, ok: bool) -> None: ...
    def ask_permission(self, req: PermissionRequest) -> PermissionDecision: ...
    # Optional (agent guards with getattr): first-use git account picker.
    # Returns (email, remote_prefixes, persist) or None to run generic-rails-only.
    def setup_git_policy(self, candidates: list) -> tuple | None: ...
    def on_iteration(self, i: int, prompt_tokens: int, num_ctx: int) -> None: ...
    def on_compact_start(self) -> None: ...
    def on_compact(self, note_path: str, fill_before: float) -> None: ...
    # Optional (agent guards with getattr): chars streamed by the note drafter.
    def on_note_progress(self, chars: int) -> None: ...


@dataclass
class SessionStats:
    """Cumulative since launch — rendered by /session."""
    started_at: float = field(default_factory=time.time)
    turns: int = 0
    steps: int = 0
    tool_calls: int = 0
    salvaged: int = 0            # tool calls the text-fallback parser recovered
    failures: int = 0
    nudges: int = 0
    compactions: int = 0
    tokens_in: int = 0           # prompt tokens processed, summed per request
    tokens_out: int = 0
    loc_added: int = 0           # net line growth per write/edit
    loc_removed: int = 0
    commands_run: int = 0
    files_touched: set[str] = field(default_factory=set)


@dataclass
class TurnResult:
    text: str
    iterations: int = 0
    tool_calls: int = 0
    salvaged: int = 0                # calls recovered by the text-fallback parser
    failures: int = 0
    nudges: int = 0                  # harness verification nudges injected
    compactions: int = 0             # mid-turn context compactions
    output_tokens: int = 0
    context_tokens: int = 0          # prompt_eval_count of the LAST call = fill
    output_tps: float = 0.0
    aborted: str = ""                # non-empty = why the turn was cut short


MUTATING_TOOLS = ("write_file", "edit_file")

# run_command reports "[exit code: N]" on its last line instead of raising
_NONZERO_EXIT = re.compile(r"\[exit code: (?!0\])-?\d+\]\s*$")

# A command that exits 0 while REPORTING failure in its output. Live 2026-07-25
# (T19): the agent's own `verify_game.py` printed "Block break: FAIL" and exited
# 0, so every re-run looked like a success to the loop detector and the
# "same failure 3 times — stop and rethink" rail could never fire while the
# agent rewrote the same file against the same unchanged symptom.
#
# Deliberately conservative: an UPPERCASE FAIL/FAILED token (a script shouting
# its own verdict), a Python traceback, or an assertion. Lowercase "1 failed"
# from pytest needs no help here — that already exits nonzero. The negative
# lookbehind keeps "0 FAILED" summaries from counting as failures.
_REPORTED_FAILURE = re.compile(
    r"Traceback \(most recent call last\)"
    r"|\bAssertionError\b"
    r"|(?<!\d )\bFAIL(?:ED)?\b"
)

# Commands that only LOOK at the workspace. Running one of these must not count
# as having verified an edit: on 2026-07-24 an agent wrote a file, ran
# `git status; git diff --stat`, and the harness cleared its "unverified edit"
# flag — so the turn ended with the work uncommitted and the verification nudge
# never fired. Looking at a change is not exercising it.
_INSPECT_ONLY = re.compile(
    r"^(?:git\s+(?:status|diff|log|show|branch|remote|config|ls-files|rev-parse)"
    r"|gh\s+(?:auth\s+status|\w+\s+(?:view|list|status|checks))"
    r"|dir|ls|tree|type|cat|where|echo|pwd|cd"
    r"|get-content|get-childitem|gci|gc|format-hex|select-string|test-path)\b",
    re.IGNORECASE,
)

# What the model may CLAIM in its final report -> how the harness would have SEEN
# it actually happen. The harness records every command; it never has to take the
# model's word for what it did (same principle as context.files_touched()).
_CLAIM_EVIDENCE = [
    ("committed", r"\bcommitt?(?:ed|ing)\b", r"\bgit\s+commit\b"),
    ("pushed", r"\bpush(?:ed|ing)\b", r"\bgit\s+push\b"),
    ("opened a pull request",
     r"\b(?:pull request|PR)\b[^.]{0,40}\b(?:open(?:ed)?|creat(?:ed|ing))\b"
     r"|\b(?:open(?:ed)?|creat(?:ed|ing))\b[^.]{0,40}\b(?:pull request|PR)\b",
     r"\bgh\s+pr\s+create\b"),
    ("commented on the pull request",
     r"\bcomment(?:ed)?\b[^.]{0,40}\b(?:pull request|PR)\b"
     r"|\b(?:pull request|PR)\b[^.]{0,40}\bcomment(?:ed)?\b",
     r"\bgh\s+pr\s+comment\b|\bgh\s+issue\s+comment\b"),
    ("merged", r"\bmerg(?:ed|ing)\b", r"\bgh\s+pr\s+merge\b|\bgit\s+merge\b"),
]

# How many times a turn may return NOTHING (no tool call, no text) before the
# harness stops re-prompting and lets the empty answer stand. Bounded so a model
# that is genuinely wedged cannot spin the loop forever.
_MAX_EMPTY_REPLIES = 3

# How many replies in a row may produce NO tool call before the harness stops
# waiting for the model to act on its own. Two is normal (think, then a nudge
# lands); by the third the model is narrating work instead of doing it.
#: Early-finish pushbacks available at once. Refilled by real progress — see
#: `Agent._refill_nudge_budgets`.
_PLAN_NUDGE_BUDGET = 2

_NO_ACTION_STRIKES = 3
# ...and how many such replies before we stop pushing and let the turn end.
# Bounded for the same reason as _MAX_EMPTY_REPLIES: a wedged model must not
# spin the loop forever.
_MAX_NO_ACTION_REPLIES = 6

# Narration nudge (fires at strikes 1..2, before the generic no-action backstop):
# the model announced its OWN intent to act AND wrote out a command, but called
# no tool. First-person intent is the discriminator that keeps a final summary
# which merely mentions a command ("you can run pytest") from being nudged.
_INTENT_RE = re.compile(
    r"\b(?:i['’ ]?ll|i will|i['’ ]?m going to|i am going to|let me|"
    r"let['’ ]?s|next[, ]+i|now[, ]+i|i need to|i['’ ]?m now|"
    r"first[, ]+i|i plan to|i should now|i want to)\b",
    re.IGNORECASE,
)
# A shell command written as prose: a shell-tagged code fence, or a line that
# starts with a command verb (after an optional prompt marker like `$`/`PS>`).
_SHELL_VERBS = (
    "grep", "awk", "sed", "cat", "ls", "dir", "find", "sort", "uniq", "wc",
    "head", "tail", "cut", "tr", "nmap", "nikto", "curl", "wget", "ss",
    "netstat", "iptables", "ufw", "systemctl", "journalctl", "fail2ban-client",
    "chmod", "chown", "python", "python3", "py", "pytest", "node", "npm",
    "git", "docker", "openssl", "sha256sum", "md5sum",
    "Get-Content", "Select-String", "Get-ChildItem", "Get-WinEvent",
)
_FENCE_SHELL_RE = re.compile(
    r"```(?:bash|sh|shell|console|powershell|ps1?|zsh|text|cmd)\b", re.IGNORECASE
)

# Unwritten-file claim (measured 2026-08-22, purple eval): after ONE real read,
# the 8B declared it had WRITTEN jail.local and that configparser PARSED it —
# both invented; the workspace held no such file. A filename token (with an
# extension whose first char is a LETTER, so an IP like 203.0.113.45 or a
# version 1.2.3 is not mistaken for a file) sitting next to a write/verify verb,
# for a file that is not on disk, is a provably false completion claim.
_FILENAME_RE = re.compile(r"([A-Za-z0-9_][\w./\\-]*\.[A-Za-z][A-Za-z0-9]{0,7})")
_CLAIM_VERB_RE = re.compile(
    r"\b(?:wrote|written|creat(?:e|ed|es)|saved?|generat(?:e|ed|es)|add(?:ed)?|"
    r"produc(?:e|ed|es)|populat(?:e|ed|es)|output(?:ted)?|pars(?:e|ed|es)|"
    r"verif(?:y|ied|ies)|validat(?:e|ed|es)|confirm(?:ed)?)\b",
    re.IGNORECASE,
)
# How many unwritten-file callouts a single turn may spend. Once is too few for
# this brain: live 2026-08-22 the 8B answered the first callout with a SECOND
# over-claim ("here's the powershell that verifies it", still nothing on disk)
# and, the rail being once-per-turn like _claim_nudge, sailed through. A small
# budget (then yield to the no-action backstop) gives the repeat a second push
# without risking a loop.
_UNWRITTEN_BUDGET = 3

# A negation near the filename means the model is being HONEST about not having
# done it ("could not create jail.local", "did not verify") — never nudge that.
_CLAIM_NEG_RE = re.compile(
    r"\b(?:not|never|unable|fail(?:ed|s)?|couldn|cannot|can't|didn|won't|"
    r"without|skip(?:ped)?|no longer)\b|n't",
    re.IGNORECASE,
)
# A command verb at the start of a line (after an optional prompt marker like
# `$` / `PS>`), OR just inside a backtick span — the two ways a narrated command
# actually appears ("Let me run `grep ...`" puts the verb mid-line, in backticks).
_CMD_LINE_RE = re.compile(
    r"(?:(?:^|\n)\s*(?:PS[^>\n]*>|\$|#|>)?\s*|`)(?:%s)\b"
    % "|".join(re.escape(v) for v in _SHELL_VERBS),
    re.IGNORECASE,
)

# How many images may hold their pixels in context at once. A vision payload is
# re-sent with EVERY subsequent request, so an agent that screenshots its way
# through a long task would quietly spend its whole window on stale pictures.
_MAX_LIVE_IMAGES = 2

# Below this many tool calls, a turn that ends with unticked plan items is
# most likely a PLANNING turn ("plan the work"), not a long-horizon run
# quitting early. T19 run 4 stopped after 25 tool calls; a plan-and-report
# turn uses one or two.
_MIN_TOOLS_FOR_PLAN_NUDGE = 5

# Content that changes between two runs of the same command WITHOUT the outcome
# changing. Masked before fingerprinting, or every `pytest` would look novel
# purely because it reported a different duration.
_VOLATILE = [
    (re.compile(r"\d+\.\d+"), "#"),                     # durations, versions
    (re.compile(r"0x[0-9a-fA-F]+"), "#"),               # object addresses
    (re.compile(r"[A-Za-z]:\\[^\s\"']+|/tmp/[^\s\"']+"), "#"),  # abs/temp paths
]


def _fingerprint(output: str) -> str:
    """Identify a failure by WHAT it says, ignoring run-to-run noise.

    Integers survive masking on purpose: "18 failed" -> "2 failed" is real
    progress and must read as a different failure, while "in 1.71s" -> "in
    2.10s" must not.
    """
    text = output[-2000:]  # the error lives at the tail (tracebacks, summaries)
    for pattern, repl in _VOLATILE:
        text = pattern.sub(repl, text)
    return hashlib.sha1(" ".join(text.split()).encode()).hexdigest()[:16]


# A filename inside a plan item: a stem of 2+ chars containing a letter, plus a
# 2-4 letter extension. Both minimums are load-bearing against prose: a 1-char
# extension would read "e.g." and "i.e." as files, and a stem with no letter
# would read the "1.5" in "1.5x scale" as one.
_FILE_TOKEN = re.compile(r"\b([\w.\\/-]{2,})\.([A-Za-z]{2,4})\b")


# A plan item's REQUIREMENT, stripped of the status annotation the harness
# itself asks for ("(PASS — ...)", "— won't do: no hardware"). Comparing whole
# lines made the goalpost rail fire on honest bookkeeping.
_ANNOTATION = re.compile(r"\s*(?:\([^()]*\)|[—-]{1,2}\s.*)\s*$")


def _requirement(item: str) -> str:
    text = item.strip()
    for _ in range(3):                    # peel a couple of trailing notes
        stripped = _ANNOTATION.sub("", text).strip()
        if stripped == text or not stripped:
            break
        text = stripped
    return text.lower()


def _statements(command: str) -> list[str]:
    return [s.strip() for s in re.split(r"&&|\|\||[;\n|]", command) if s.strip()]


def _verifies(command: str) -> bool:
    """True if the command could actually exercise/persist work, not just look."""
    return any(not _INSPECT_ONLY.match(s) for s in _statements(command))


class Agent:
    def __init__(
        self,
        cfg: Config,
        backend: ChatBackend,
        ui: UI,
        ctx: ContextManager | None = None,
        tracer: Tracer | None = None,
    ):
        self.cfg = cfg
        self.backend = backend
        self.ui = ui
        self.ctx = ctx
        self.tracer = tracer
        self.messages: list[dict[str, Any]] = [
            {"role": "system", "content": build_system_prompt(cfg)}
        ]
        self._tools = {t.name: t for t in toolbox.get_tools()}
        self._schemas = toolbox.get_schemas()
        self._dirty: list[str] = []   # files mutated since the last run_command
        self._nudged = False          # one verification nudge per turn, max
        self._claim_nudged = False    # one unsupported-claim nudge per turn, max
        self._unwritten_nudges_left = _UNWRITTEN_BUDGET  # unwritten-file callouts left this turn
        self._empty_replies = 0       # consecutive no-tool-call, no-text replies
        self._no_action_replies = 0   # consecutive no-tool-call replies, text or not
        self._commands_this_turn: list[str] = []
        self._tools_this_turn: list[str] = []
        self._task = ""               # current turn's user request, verbatim
        # normalized command -> {failure fingerprint -> how many times seen}
        self._cmd_fails: dict[str, dict[str, int]] = {}
        self._mutations_since_plan = 0        # edits since PLAN.md was touched
        self._plan_truth_nudged = False       # one pre-ticked-plan callout per turn
        self._goalpost_nudged = False         # one reworded-acceptance callout per turn
        self._plan_items: dict[str, bool] | None = None  # last seen PLAN.md checkboxes
        # Seeded from the plan ON DISK, not left None. Live miss, 2026-07-26:
        # `_checkpoint_ticks` took its baseline from the first PLAN.md WRITE, so
        # the very first tick of a run — the one recording work already
        # finished, which is precisely the state worth a restore point — was
        # always swallowed as "nothing to diff against". A resumed run inherits
        # a plan that already exists; the baseline is that file, not the first
        # time the agent happens to touch it.
        self._ckpt_items: dict[str, bool] | None = self._read_plan_items() or None
        self._variants = variants.VariantTracker()        # debug2.py, debug3.py, debug4.py…
        self._paralysis = paralysis.ParalysisTracker()    # reading the same files in circles
        self._image_digests: list[str] = []   # recent see_image hashes
        self._plan_nudges_left = _PLAN_NUDGE_BUDGET   # push back on an early finish
        self._nudge_refills_left = 4          # progress restores it, but not forever
        self._skills_hinted: set[str] = set()  # skills already pointed at, once each
        self._git_policy_prompted = False     # first-use git account setup, once
        self.session = SessionStats()

    def _trace(self, kind: str, **fields: Any) -> None:
        if self.tracer:
            self.tracer.emit(kind, **fields)

    def clear(self) -> None:
        self.messages = self.messages[:1]

    def switch_profile(self, name: str) -> None:
        """Live brain+persona swap for the /profile slash-command.

        Applies the profile bundle onto cfg (which first resets the profile-owned
        fields to defaults, so purple->coding restores qwen, not a half-purple
        hybrid), retargets the running backend — model, sampling, ctx, think —
        and rebuilds the system prompt IN PLACE so the new persona and its rules
        take effect from the next turn without dropping the conversation. The KV
        prefix changes with the system prompt; that reprocessing cost is the
        price of a live brain swap and is expected."""
        from .config import _apply_profile  # bundle applier (same reset logic)
        _apply_profile(self.cfg, name)
        b = self.backend
        b.model = self.cfg.brain_model
        b.num_ctx = self.cfg.num_ctx
        b.temperature = self.cfg.temperature
        b.top_p = self.cfg.top_p
        b.think = self.cfg.think
        self.messages[0] = {"role": "system", "content": build_system_prompt(self.cfg)}
        self._trace("profile_switch", profile=self.cfg.profile,
                    model=b.model, ctx=b.num_ctx, persona=self.cfg.persona)

    def compact_now(
        self, on_progress: Callable[[int], None] | None = None
    ) -> str | None:
        """Manual /compact: checkpoint + prune, regardless of watermark."""
        if self.ctx is None:
            return None
        self.messages, note = self.ctx.compact(
            self.messages, reason="manual /compact", task=self._task or None,
            on_progress=on_progress or self._note_progress,
        )
        return note

    def note_now(
        self, reason: str = "manual /note",
        on_progress: Callable[[int], None] | None = None,
    ) -> str | None:
        """Checkpoint to disk without pruning anything (/note, session exit)."""
        if self.ctx is None:
            return None
        return self.ctx.write_note(
            self.messages, reason, on_progress or self._note_progress
        )

    @property
    def _note_progress(self) -> Callable[[int], None] | None:
        """Optional UI hook: how many chars the note drafter has streamed.

        A drafting note is the longest wait in the harness with nothing else on
        screen; a rising count is the difference between "working" and "wedged".
        """
        return getattr(self.ui, "on_note_progress", None)

    # ------------------------------------------------------------------ turn
    def run_turn(self, user_input: str) -> TurnResult:
        # Refresh the system prompt: picks up skills the agent wrote itself
        # and memory edits. Only swapped when changed (preserves KV prefix).
        fresh = build_system_prompt(self.cfg)
        if fresh != self.messages[0]["content"]:
            self.messages[0]["content"] = fresh

        # Expand any [img <path>] tokens (from Alt+V clipboard paste) into
        # base64 images on the message — the vision brain reads them directly.
        user_text, images = attach_images(user_input, self.cfg.workspace)
        user_msg: dict[str, Any] = {"role": "user", "content": user_text}
        if images:
            user_msg["images"] = images
        self.messages.append(user_msg)
        result = TurnResult(text="")
        consecutive_failures = 0
        tps_samples: list[float] = []
        self._dirty.clear()
        self._nudged = False
        self._claim_nudged = False
        self._unwritten_nudges_left = _UNWRITTEN_BUDGET
        self._empty_replies = 0
        self._no_action_replies = 0
        self._commands_this_turn.clear()
        self._tools_this_turn.clear()
        self._task = user_text
        self._cmd_fails.clear()
        self.session.turns += 1
        self._trace("turn_start", turn=self.session.turns, user=user_text[:300])

        # First-use git identity setup: if this task is a git/publish task and no
        # policy is configured, ask which account BEFORE the agent starts, so the
        # policy is in the system prompt from the first step.
        if self._git_setup_needed() and self._task_wants_git(user_input):
            self._run_git_setup()

        if hint := self._skill_hint(user_input):
            self.messages.append({"role": "user", "content": hint})

        for iteration in range(1, self.cfg.max_tool_iters + 1):
            result.iterations = iteration

            # Loop-top is a safe boundary: a tool result (or the user input)
            # just landed. The manager reads the real fuel gauge continuously.
            if self.ctx and self.ctx.should_compact(dirty=bool(self._dirty)):
                fill_before = self.ctx.last_fill
                self.ui.on_compact_start()
                self.messages, _ = self.ctx.compact(
                    self.messages, task=self._task, on_progress=self._note_progress
                )
                result.compactions += 1
                self.session.compactions += 1
                self.ui.on_compact(str(self.ctx.note_path), fill_before)
                self._trace("compact", fill=round(fill_before, 2))

            self.ui.on_request_start()
            reply = self.backend.chat(
                self.messages,
                tools=self._schemas,
                on_content=self.ui.on_content,
                on_thinking=self.ui.on_thinking,
            )
            self.messages.append(reply.to_message())
            result.output_tokens += reply.stats.output_tokens
            result.context_tokens = reply.stats.prompt_tokens
            self.session.steps += 1
            self.session.tokens_in += reply.stats.prompt_tokens
            self.session.tokens_out += reply.stats.output_tokens
            if reply.stats.output_tps:
                tps_samples.append(reply.stats.output_tps)
            if self.ctx:
                self.ctx.observe(reply.stats.prompt_tokens)
            self.ui.on_iteration(
                iteration, reply.stats.prompt_tokens, self.cfg.num_ctx
            )

            if not reply.tool_calls:
                # Counted here, before any rail claims the reply: a drought is
                # replies without ACTION, no matter which nudge answers them.
                self._no_action_replies += 1
                leak = self._detect_leak(reply)
                if leak and consecutive_failures < self.cfg.max_consecutive_failures:
                    consecutive_failures += 1
                    result.failures += 1
                    self.messages.append({"role": "user", "content": leak})
                    self._trace("nudge", why="leak")
                    continue
                if nudge := self._claim_nudge(reply.content):
                    result.nudges += 1
                    self.messages.append({"role": "user", "content": nudge})
                    self._trace("nudge", why="unsupported_claim")
                    continue
                if nudge := self._unwritten_file_nudge(reply.content):
                    result.nudges += 1
                    self.messages.append({"role": "user", "content": nudge})
                    self._trace("nudge", why="unwritten_file")
                    continue
                if nudge := self._verification_nudge():
                    result.nudges += 1
                    self.messages.append({"role": "user", "content": nudge})
                    self._trace("nudge", why="verify")
                    continue
                if nudge := self._unfinished_plan_nudge():
                    result.nudges += 1
                    self.messages.append({"role": "user", "content": nudge})
                    self._trace("nudge", why="unfinished_plan")
                    continue
                if nudge := self._stall_nudge(
                    reply.content, reply.thinking_truncated, reply.content_truncated
                ):
                    result.nudges += 1
                    self.messages.append({"role": "user", "content": nudge})
                    self._trace(
                        "nudge",
                        why="deliberation" if reply.content_truncated
                        else "rumination" if reply.thinking_truncated
                        else "stall",
                    )
                    continue
                # Narrated a command but called nothing: catch it early with a
                # targeted "run it" before the generic backstop below.
                if nudge := self._narration_nudge(reply.content):
                    result.nudges += 1
                    self.messages.append({"role": "user", "content": nudge})
                    self._trace("nudge", why="narration",
                                strikes=self._no_action_replies)
                    continue
                # Backstop: the specific rails above are all exhaustible, and a
                # model that keeps TALKING can outlive every one of them.
                if nudge := self._no_action_nudge():
                    result.nudges += 1
                    self.messages.append({"role": "user", "content": nudge})
                    self._trace("nudge", why="no_action", strikes=self._no_action_replies)
                    continue
                result.text = reply.content
                break

            self._no_action_replies = 0  # a tool ran: the drought is over
            step_failed = False
            for call in reply.tool_calls:
                result.tool_calls += 1
                if getattr(call, "salvaged", False):
                    result.salvaged += 1
                    self.session.salvaged += 1
                t0 = time.time()
                ok, output = self._execute(call.name, call.arguments)
                hit = self._post_tool_nudge(call.name, call.arguments, ok, output)
                self._trace(
                    "tool", tool=call.name,
                    args=args_digest(call.name, call.arguments), ok=ok,
                    ms=int((time.time() - t0) * 1000),
                    **({"salvaged": True} if getattr(call, "salvaged", False) else {}),
                    **({} if ok else {"err": output[:200]}),
                )
                if not ok:
                    step_failed = True
                    result.failures += 1
                if ok and self.ctx and (gauge := self.ctx.gauge()):
                    output = f"{output}\n\n{gauge}"
                self.messages.append(
                    {"role": "tool", "tool_name": call.name, "content": output}
                )
                if ok and call.name == "see_image":
                    self._attach_image(call.arguments)
                if hit:
                    why, harness_msg = hit
                    result.nudges += 1
                    self.messages.append({"role": "user", "content": harness_msg})
                    self._trace("nudge", why=why)
            consecutive_failures = consecutive_failures + 1 if step_failed else 0
            if consecutive_failures >= self.cfg.max_consecutive_failures:
                result.aborted = (
                    f"{consecutive_failures} consecutive failing steps — aborting turn"
                )
                break
        else:
            result.aborted = f"hit max_tool_iters ({self.cfg.max_tool_iters})"
            if self.ctx:  # checkpoint so a follow-up "continue" loses nothing
                self.ctx.write_note(self.messages, "aborted: max_tool_iters")

        if tps_samples:
            result.output_tps = sum(tps_samples) / len(tps_samples)
        self.session.tool_calls += result.tool_calls
        self.session.failures += result.failures
        self.session.nudges += result.nudges
        self._trace(
            "turn_end", iters=result.iterations, tools=result.tool_calls,
            failures=result.failures, nudges=result.nudges,
            ctx=result.context_tokens,
            **({"salvaged": result.salvaged} if result.salvaged else {}),
            **({"aborted": result.aborted} if result.aborted else {}),
            text=result.text[:200],
        )
        return result

    # ------------------------------------------------------------- internals
    def _execute(self, name: str, args: dict[str, Any]) -> tuple[bool, str]:
        tool = self._tools.get(name)
        if tool is None:
            msg = (
                f"Unknown tool '{name}'. Available tools: "
                f"{', '.join(self._tools)}. Call one of those instead."
            )
            self.ui.on_tool_result(name, msg, ok=False)
            return False, msg
        # Fallback: a git identity-relevant command arrived without the turn-start
        # setup having fired (task not phrased as git). Establish the policy now,
        # before the permission prompt so its announce and the guard use it.
        if name == "run_command" and self._git_setup_needed():
            from .git_guard import needs_policy
            if needs_policy(str(args.get("command") or "")):
                self._run_git_setup()
        self.ui.on_tool_start(name, args)
        if req := tool.permission(self.cfg, args):
            if isinstance(req, str):  # tolerate legacy plain-string actions
                req = PermissionRequest(action=req)
            # Menus block on a keypress with no upper bound — trace both edges
            # so an outside supervisor can tell "parked on a menu" from
            # "wedged" (a 16-minute invisible park was observed live).
            self._trace("permission", tool=name, risk=req.risk,
                        action=req.action[:200])
            asked_at = time.time()
            decision = self.ui.ask_permission(req)
            self._trace("permission_result", allowed=decision.allowed,
                        waited_s=round(time.time() - asked_at, 1))
            if not decision.allowed:
                msg = "The user DENIED permission for this action."
                if decision.reason:
                    msg += f" The user says: {decision.reason}"
                else:
                    msg += (
                        " Do not retry it; choose a different approach or "
                        "finish with what you have."
                    )
                self.ui.on_tool_result(name, msg, ok=False)
                return False, msg
        lines_before = (
            self._count_lines(args.get("path")) if name in MUTATING_TOOLS else 0
        )
        try:
            output = toolbox.execute(
                tool, self.cfg, args,
                progress=getattr(self.ui, "on_tool_progress", None),
            )
            self._tools_this_turn.append(name)
            if name in MUTATING_TOOLS:
                path = args.get("path")
                if path and path not in self._dirty:
                    self._dirty.append(path)
                if path:
                    self.session.files_touched.add(str(path))
                    delta = self._count_lines(path) - lines_before
                    if delta >= 0:
                        self.session.loc_added += delta
                    else:
                        self.session.loc_removed += -delta
            elif name == "run_command":
                cmd = str(args.get("command") or "")
                self._commands_this_turn.append(cmd)
                # Only a command that could EXERCISE the work clears the
                # unverified-edit flag; `git status` proves nothing.
                if _verifies(cmd):
                    self._dirty.clear()
                self.session.commands_run += 1
            self.ui.on_tool_result(name, output, ok=True)
            return True, output
        except toolbox.ToolError as e:
            self.ui.on_tool_result(name, str(e), ok=False)
            return False, f"TOOL ERROR: {e}"
        except Exception as e:  # harness bug — still keep the loop alive
            msg = f"TOOL CRASH ({type(e).__name__}): {e}"
            self.ui.on_tool_result(name, msg, ok=False)
            return False, msg

    # ------------------------------------------------------------------ vision
    def _attach_image(self, args: dict[str, Any]) -> None:
        """Deliver the pixels that `see_image` just validated.

        A tool result is a `role: "tool"` message, and Ollama carries images on
        ordinary messages — so the picture arrives as the user turn the harness
        appends right behind the tool result. The wording matters as much as the
        payload: the model is told to describe what it SEES before concluding
        anything, because the failure this closes (S5) was not blindness but
        confident interpretation of a proxy it had never actually looked at.
        """
        from .tools.vision import load_image  # late: keeps the tool self-contained

        path = str(args.get("path") or "")
        try:
            b64, summary = load_image(self.cfg, path)
        except Exception:
            return  # the tool result already carries anything worth reporting
        looking_for = str(args.get("looking_for") or "").strip()
        # Looking at a byte-identical image again means the last change did not
        # affect what you are looking at. Live 2026-07-25 (T19): five
        # consecutive screenshots were the SAME 15,801 bytes — a start-screen
        # overlay the capture script never dismissed — while the agent rewrote
        # its renderer between each one. It read each image afresh and never
        # noticed they were the same picture. The harness can just hash them.
        digest = hashlib.sha1(b64.encode()).hexdigest()[:16]
        repeat = digest in self._image_digests
        self._image_digests.append(digest)
        del self._image_digests[:-4]
        # Measure the frame as well as showing it. "Mostly blue" is an
        # impression; "25 distinct colours" is a fact the model can act on, and
        # it arrives attached to the picture instead of buried in a skill.
        frame = self._frame_stats(path)
        self.messages.append({
            "role": "user",
            "content": (
                f"[harness] Here is {summary}."
                + (f" Measured: {frame.summary()}." if frame else "")
                + (f" You are checking: {looking_for}" if looking_for else "")
                + "\nDescribe what you actually SEE — shapes, colours, layout, "
                "anything missing, blank or broken — before drawing any "
                "conclusion. If it does not show what you expected, that is a "
                "real defect in what you built, not a bad screenshot."
                + (
                    "\n\n[harness] WARNING: this is pixel-for-pixel the SAME "
                    "image you already looked at. Nothing you changed since "
                    "then affected it. Stop editing and establish WHY: are you "
                    "capturing before the app starts (an overlay or start "
                    "screen still up?), screenshotting a stale file, serving "
                    "cached code, or changing something that never runs? Fix "
                    "what you are MEASURING before you change the app again."
                    if repeat else ""
                )
                + (
                    "\n\n[harness] WARNING: this frame is nearly EMPTY — it "
                    "holds almost no distinct colours, which means almost "
                    "nothing is drawn in it. A background colour plus some UI "
                    "chrome is not a rendered scene. Before theorising about "
                    "why it LOOKS wrong, COUNT what exists: how many objects "
                    "are in the scene, how many are enabled and visible, how "
                    "many sit within view of the camera. If the data is there "
                    "and the objects are not, nothing about cameras, lighting, "
                    "drivers or the environment can explain it — the objects "
                    "were never created. Count first, then theorise."
                    if (frame and frame.sparse) else ""
                )
            ),
            "images": [b64],
        })
        self._trace(
            "image", path=path[:120], summary=summary,
            sparse=bool(frame and frame.sparse),
        )
        self._prune_old_images()

    def _frame_stats(self, path: str):
        """Measure the image on disk. None whenever we cannot do it exactly."""
        from .framestats import stats
        from .tools.fs import jail
        try:
            return stats(jail(self.cfg, path).read_bytes())
        except Exception:
            return None

    def _prune_old_images(self) -> None:
        """Keep pixels for the most recent images only; older ones keep text.

        What the model concluded from an old screenshot is already in the
        transcript, so dropping the payload costs almost nothing — the same way
        a human remembers a screenshot they looked at ten minutes ago without
        keeping it open.
        """
        live = 0
        for msg in reversed(self.messages):
            if "images" not in msg:
                continue
            live += 1
            if live > _MAX_LIVE_IMAGES:
                msg.pop("images", None)
                msg["content"] = str(msg.get("content", "")) + (
                    " [image dropped from context to save tokens — call "
                    "see_image again if you need another look]"
                )

    def _count_lines(self, path: Any) -> int:
        if not path:
            return 0
        try:
            p = (self.cfg.workspace / str(path)).resolve()
            if not p.is_file():
                return 0
            return len(p.read_text(encoding="utf-8", errors="replace").splitlines())
        except OSError:
            return 0

    # ------------------------------------------------------- git policy setup
    def _git_setup_needed(self) -> bool:
        """Ask for a git account only when: no policy is configured, this is an
        interactive human session (not -y), it hasn't been asked yet this
        session, and the UI can actually show the picker."""
        return (
            not self.cfg.yolo
            and not self._git_policy_prompted
            and not self.cfg.git_allowed_email
            and getattr(self.ui, "setup_git_policy", None) is not None
        )

    def _task_wants_git(self, user_input: str) -> bool:
        from .tools.skills import match_skills  # late: avoid import cycles
        try:
            return any(e.name == "use-github" for e in match_skills(self.cfg, user_input))
        except OSError:
            return False

    def _run_git_setup(self) -> None:
        """Detect accounts, ask the UI to pick one, and apply the choice."""
        self._git_policy_prompted = True  # ask at most once, even if declined
        from .git_policy import detect_accounts
        try:
            candidates = detect_accounts(self.cfg)
        except Exception:
            candidates = []
        choice = self.ui.setup_git_policy(candidates)
        if choice:
            self.apply_git_policy(*choice)
        else:
            self._trace("git_policy", configured=False)

    def apply_git_policy(self, email: str, prefixes: list[str], persist: bool) -> bool:
        """Set the session policy (and optionally persist it), then refresh the
        system prompt so the injected policy block is present going forward."""
        self.cfg.git_allowed_email = email
        self.cfg.git_allowed_remote_prefixes = list(prefixes)
        self._git_policy_prompted = True
        saved = False
        if persist:
            from .git_policy import save_policy
            try:
                save_policy(email, self.cfg.git_allowed_remote_prefixes)
                saved = True
            except OSError:
                pass
        self.messages[0]["content"] = build_system_prompt(self.cfg)
        self._trace("git_policy", configured=True, email=email, persisted=saved)
        return saved

    def _skill_hint(self, user_input: str) -> str | None:
        """Name the matching skill outright instead of hoping the model looks.

        The system prompt already says "load the matching skill BEFORE
        starting"; live on 2026-07-21 the model ignored it for a whole run and
        improvised a wrong answer in the exact area a skill covered. Hint once
        per skill per session — repeating it every turn would just become noise.
        """
        from .tools.skills import match_skills  # late: avoid import cycles

        try:
            matches = match_skills(self.cfg, user_input)
        except OSError:
            return None
        fresh = [e for e in matches if e.name not in self._skills_hinted]
        if not fresh:
            return None
        self._skills_hinted.update(e.name for e in fresh)
        # Weak-brain path: INLINE the top skill's body rather than name it. The
        # 8B ignored the "load it with use_skill" hint and never fetched the
        # skill (measured 2026-08-22), so progressive disclosure didn't reach it
        # at all — force-feed the playbook, name the rest for use_skill.
        if getattr(self.cfg, "inline_skills", False):
            from .tools.skills import skill_body
            top = fresh[0]
            self._trace("skill_hint", skills=[e.name for e in fresh],
                        inlined=top.name)
            extra = ""
            if len(fresh) > 1:
                extra = ("\n\nOther skills that may also apply (load with "
                         "use_skill if needed): "
                         + ", ".join(e.name for e in fresh[1:]) + ".")
            return (
                f"[harness] This task matches the skill '{top.name}'. Follow "
                f"this playbook now, step by step, before anything else:\n\n"
                f"{skill_body(top)}{extra}"
            )
        lines = "\n".join(f"- {e.name}: {e.description}" for e in fresh)
        self._trace("skill_hint", skills=[e.name for e in fresh])
        return (
            "[harness] These skills look relevant to this request:\n"
            f"{lines}\n"
            "Load the most relevant one with use_skill NOW, before any other "
            "tool call, and follow it. If after reading it you judge it does "
            "not apply, say so in one line and continue."
        )

    def _claim_nudge(self, text: str) -> str | None:
        """Catch a final report that claims work the harness never saw happen.

        The worst observed failure (2026-07-24, unattended `-y`): the agent did
        steps 1-2 of a 7-step GitHub task, then wrote a confident past-tense
        summary claiming all of it — inventing specifics ("Created PR #1",
        "Squash-merged", "the feature branch has been cleaned up") while the
        README sat uncommitted. Under long-horizon autonomy a false success is
        worse than a visible stall, because nothing looks wrong.

        The harness does not have to trust the report: it recorded every command.
        Pattern-based, one nudge per turn, no model call.
        """
        if self._claim_nudged or not text:
            return None
        ran = " ; ".join(self._commands_this_turn)
        missing = [
            label
            for label, claim_re, evidence_re in _CLAIM_EVIDENCE
            if re.search(claim_re, text, re.IGNORECASE)
            and not re.search(evidence_re, ran, re.IGNORECASE)
        ]
        if re.search(r"\bwait(?:ed|ing)\b", text, re.IGNORECASE) and (
            "wait" not in self._tools_this_turn
        ):
            missing.append("waited")
        if not missing:
            return None
        self._claim_nudged = True
        return (
            "[harness] Your report says you " + ", ".join(missing) + " — but NO "
            "command in this turn did that, and the harness records every command "
            "you run. Either carry out the missing step(s) NOW, or rewrite your "
            "report to state exactly what you did and did not do. Never describe "
            "an action you did not take."
        )

    def _unwritten_file_nudge(self, text: str) -> str | None:
        """A final report claiming a file was written/verified, when it is not
        on disk. Measured live 2026-08-22 (purple eval): after ONE real read of
        the log, the 8B declared it had written `jail.local` and that
        configparser had parsed it — both invented; the workspace held no such
        file, and it stopped at 1 of 3 subtasks believing it had done all three.

        _claim_nudge only knows git claims, and _verification_nudge needs an
        actual unexercised EDIT to react to; a wholesale "wrote it AND verified
        it" with no edit at all falls through both. This one grounds on the
        filesystem — the named file is there or it is not — so it rarely cries
        wolf, and a nearby negation ("could not create X") is treated as honesty,
        not a claim. Profile-agnostic: a coding brain that claims a file it never
        wrote is the same defect. Up to _UNWRITTEN_BUDGET callouts per turn — the
        8B answers the first with a second over-claim, so once is too few."""
        if self._unwritten_nudges_left <= 0 or not text:
            return None
        missing: list[str] = []
        for m in _FILENAME_RE.finditer(text):
            name = m.group(1).strip("`\"'")
            window = text[max(0, m.start() - 48): m.end() + 48]
            if not _CLAIM_VERB_RE.search(window):
                continue
            if _CLAIM_NEG_RE.search(window):        # "could not create X" = honest
                continue
            # A filename INSIDE parentheses on its line is an aside — most often
            # a narrated tool-call arg, e.g. "verified with run_command(type
            # summary.md)" — not a standalone "I wrote X". _detect_leak owns that
            # shape; skip it here so this rail stays about produced-file claims.
            line_before = text[text.rfind("\n", 0, m.start()) + 1: m.start()]
            if line_before.count("(") > line_before.count(")"):
                continue
            if name in missing:
                continue
            if not self._file_exists_anywhere(name):
                missing.append(name)
        if not missing:
            return None
        self._unwritten_nudges_left -= 1
        named = ", ".join(f"`{n}`" for n in missing[:4])
        is_are = "that file is" if len(missing) == 1 else "those files are"
        return (
            f"[harness] Your report says you wrote or verified {named} — but "
            f"{is_are} NOT in the workspace, and the harness sees every file you "
            "write. Writing a file and verifying it are TOOL calls (write_file, "
            "then run_command to run the check), not something a summary can "
            "assert into being. Do it now — write the file, then run the check "
            "and read its REAL output — or correct your report to state exactly "
            "what you did and did not do."
        )

    def _plan_todo(self, limit: int = 4) -> list[str]:
        """Unchecked '- [ ]' items from the workspace PLAN.md, if it has one."""
        try:
            text = (self.cfg.workspace / ".duende" / "PLAN.md").read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            return []
        todo = [
            line.strip()[5:].strip()
            for line in text.splitlines()
            if line.strip().startswith("- [ ]")
        ]
        return todo[:limit]

    def _unfinished_plan_nudge(self) -> str | None:
        """A confident final answer is not the same as a finished task.

        Live 2026-07-25 (T19, run 4): the agent fixed the blocker, looked at the
        screenshot, wrote a genuinely good report — *"Terrain IS visible!"* — and
        the turn ENDED. It had used 27 of 300 iterations. Four PLAN.md items were
        still unticked, its own frame-rate measurement (15-18 fps) was below the
        30 it had written down as the bar, block break and place did nothing, and
        README.md did not exist.

        Every existing rail waved this through, because they all look for
        something WRONG in the reply: `_stall_nudge` needs empty text,
        `_claim_nudge` needs an unsupported claim, `_verification_nudge` needs an
        unexercised edit. Here the text was substantive, accurate and modest.
        Nothing was wrong with the ANSWER — what was wrong was that the run was
        over.

        This is the S9 quiet stop wearing better clothes, and it is the specific
        way long-horizon autonomy fails: not a crash, not a lie, just stopping
        early with the budget unspent. The plan is the one durable statement of
        what "done" means, so compare against it.
        """
        if self._plan_nudges_left <= 0:
            return None
        # "Plan the work" is a legitimate request that ENDS with unticked items,
        # and a two-step planning turn is not a long-horizon run stopping early.
        # Require that this turn actually did substantial work before treating
        # its ending as premature.
        if len(self._tools_this_turn) < _MIN_TOOLS_FOR_PLAN_NUDGE:
            return None
        todo = self._plan_todo(limit=6)
        if not todo:
            return None
        self._plan_nudges_left -= 1
        return (
            "[harness] You are ending the turn, but .duende/PLAN.md still has "
            "unfinished items:\n- " + "\n- ".join(todo) + "\nYou have budget "
            "left. Continue working through them now. If one genuinely cannot "
            "be done, tick it as won't-do WITH the reason in the same line — "
            "never leave it silently unfinished, and never lower what it asks "
            "for to match what you achieved."
        )

    def _narration_nudge(self, text: str) -> str | None:
        """Wrote out a command in prose, ran nothing — push it to actually call.

        The 8B's reasoning-heavy failure mode, measured 2026-08-21 on the Purple
        Team brain: given a security prompt it writes the shell command it WOULD
        run — often in a code fence — then stops without a tool call, and (worse)
        goes on to narrate output it never obtained. The salvage parser in
        llm.py recovers JSON-shaped calls the runtime missed; this catches the
        other half — a bare command in prose that was never a structured call.

        Fires EARLY (strikes 1-2, ahead of the generic _no_action backstop) but
        only on two signals together: the model states its OWN intent to act
        (_INTENT_RE) AND a real command is visible (_CMD_LINE_RE/_FENCE_SHELL_RE).
        Requiring first-person intent is what keeps a legitimate final summary
        that merely mentions a command ("you can run pytest") from being nudged;
        when both fire, the model announced an action and didn't take it — the
        same defect for any brain, so this stays profile-agnostic.
        """
        if not text:
            return None
        if not (0 < self._no_action_replies < _NO_ACTION_STRIKES):
            return None
        if not _INTENT_RE.search(text):
            return None
        if not (_FENCE_SHELL_RE.search(text) or _CMD_LINE_RE.search(text)):
            return None
        return (
            "[harness] You wrote out a command but did not run it — a described "
            "command is not a done one, and its output is not knowable until it "
            "runs. Make the call NOW: put the command in a run_command tool call "
            "(or read_file / search if that is what you described), exactly ONE "
            "tool this reply. Then read its REAL output before you conclude "
            "anything — never continue from output you imagined."
        )

    def _no_action_nudge(self) -> str | None:
        """Talking about the work is not doing the work.

        Live 2026-07-25 (T19 run 7, supervised): the agent spent 6.5 minutes and
        several replies restating one hypothesis about why its last edit had not
        moved any pixels — "the control system overrides it every frame" — in
        five slightly different wordings, complete with "OK executing now: 1.
        read world.js 2. write debug script 3. run it" and then no tool call. It
        never ran the one cheap experiment that would have killed the theory.

        Every other rail let it through, and each for a different reason:
        `_stall_nudge` needs an EMPTY reply and this text was substantial;
        `_claim_nudge` needs a claim about work done, and it was claiming
        nothing; `_verification_nudge` needs an unexercised edit, and its edit
        had been exercised (that is how it knew the fix failed);
        `_unfinished_plan_nudge` fired — and ran out, because it only fires
        twice per turn. One reply later the loop would have accepted the prose
        as a final answer and ended the run at step 17 of 300.

        So this rail counts replies without ACTION rather than replies without
        text, and it is the last one consulted: the specific rails give better
        advice when they apply, and this one catches what outlives them.

        The instruction is deliberately about METHOD, not about any particular
        bug: run the smallest experiment that could prove the current hypothesis
        WRONG, and when a change appears to do nothing, confirm the thing you
        changed is real before explaining why it was ignored. A model reasoning
        confidently about a property the object does not have will never
        converge, because there is no observation its story cannot absorb.
        """
        if self._no_action_replies < _NO_ACTION_STRIKES:
            return None
        if self._no_action_replies > _MAX_NO_ACTION_REPLIES:
            return None
        return (
            f"[harness] That is {self._no_action_replies} replies in a row with "
            "no tool call. Announcing a step is not taking it, and restating a "
            "hypothesis does not test it — you have explained this theory "
            "several times and gathered no new evidence for any of them.\n"
            "Call exactly ONE tool in your next reply: the smallest experiment "
            "that could prove your CURRENT hypothesis WRONG. Not the fix — the "
            "experiment.\n"
            "If a change you made appears to have done nothing, the cheapest "
            "such experiment is almost always to print the ACTUAL runtime value "
            "you believe you are setting, and confirm the thing you are setting "
            "is real and is read by what you expect to read it — before "
            "explaining why something overrode it. A theory about why your "
            "correct code was ignored is worth less than one line of output."
        )

    def _stall_nudge(
        self,
        text: str,
        thinking_truncated: bool = False,
        content_truncated: bool = False,
    ) -> str | None:
        """A reply with no tool call AND no text is a stall, not an answer.

        Live 2026-07-24 (T8, unattended `-y`): the model burned a whole turn
        ruminating — it said "let me add debug output and run the tests" three
        separate times without ever doing it, and ended with "I've been going in
        circles for too long" — then returned no tool call and no content. Every
        other rail waved it through (no text to find a leaked call or an
        unsupported claim in, no unverified edits pending), so the loop accepted
        the empty string as the final answer and ended the run at step 60 of 120
        with three PLAN.md items still unticked.

        A quiet stop is the most expensive failure mode in a long-horizon
        one-shot: the budget is unspent, the work is unfinished, and nothing
        looks wrong. So push back, and name the unfinished plan items — the
        strongest available signal that the task is not in fact over.
        """
        if self._empty_replies >= _MAX_EMPTY_REPLIES:
            return None
        if text.strip() and not thinking_truncated and not content_truncated:
            return None
        self._empty_replies += 1
        todo = self._plan_todo()
        unfinished = (
            " Still unticked in .duende/PLAN.md: " + "; ".join(todo) + "."
            if todo else ""
        )
        if content_truncated:
            opening = (
                "[harness] I stopped your reply: it ran to thousands of words "
                "of weighing options against each other without calling a "
                "single tool. Deliberating is not progress — you cannot "
                "discover which approach works by reasoning about it harder. "
                "Pick the simplest one that could work, BUILD it, and let the "
                "result decide."
            )
        elif thinking_truncated:
            opening = (
                "[harness] Your reasoning was cut off — it ran for thousands of "
                "words without producing a single tool call."
            )
        else:
            opening = (
                "[harness] Your last reply contained no tool call and no text at "
                "all, so it cannot be a final answer — and you still have budget "
                "left."
            )
        return (
            opening + unfinished + " If you are stuck, stop reasoning in circles: "
            "take the smallest concrete action that produces NEW evidence — run "
            "the command you keep saying you will run, and read its output. "
            "Respond with a tool call now."
        )

    def _verification_nudge(self) -> str | None:
        """Model wants to finish with unverified edits in flight: push back once.

        Plan-file bookkeeping doesn't count as code to verify — updating
        .duende/PLAN.md checkboxes must not trigger a pointless test run.
        """
        real = [p for p in self._dirty if not p.replace("\\", "/").startswith(".duende/")]
        if not real or self._nudged:
            return None
        self._nudged = True
        files = ", ".join(real[:5])
        return (
            f"[harness] You modified {files} but have run NOTHING since. A task "
            "is not done until you have seen it work: run the code or its tests "
            "with run_command now. If verification is truly impossible here, say "
            "why in one line and then finish."
        )

    def _post_tool_nudge(
        self, name: str, args: dict[str, Any], ok: bool, output: str
    ) -> tuple[str, str] | None:
        """Harness pressure injected right after a tool result lands.

        Two failure modes seen live (2026-07-19, the Prisma turn + the
        website build): (a) the model re-runs one failing command forever,
        interleaving edits so the consecutive-failure breaker never trips —
        40 iterations burned on `npx prisma db push`; (b) it builds for
        hours without ever ticking a PLAN.md checkbox, so a later resume
        sees 13 unchecked steps and only the checkpoint note saves it.
        """
        # Recorded for EVERY tool, because reading in circles is invisible to
        # every rail that inspects a reply — the shape only exists across a
        # dozen of them. Acting tools reset it, so this can only trip on a
        # read-only call, i.e. never in competition with the branches below.
        target = str(
            args.get("path") or args.get("query") or args.get("name") or ""
        )
        stuck = self._paralysis.record(name, target)

        if name == "run_command":
            if msg := self._loop_nudge(str(args.get("command") or ""), ok, output):
                return "loop", msg
        elif ok and name in MUTATING_TOOLS:
            path = str(args.get("path") or "")
            self._checkpoint_ticks(path)
            if siblings := self._variants.record(path):
                return "variant_thrash", variants.nudge_text(siblings)
            if msg := self._goalpost_nudge(path):
                return "goalpost", msg
            if msg := self._plan_truth_nudge(path):
                return "plan_truth", msg
            if msg := self._plan_nudge(path):
                return "plan", msg
        if stuck:
            return "paralysis", paralysis.nudge_text(stuck)
        return None

    def _goalpost_nudge(self, path: str) -> str | None:
        """Catch an acceptance item REWORDED to match what was achieved.

        Live 2026-07-25 (T19): the plan item "Verify screenshot shows 3D world
        with HUD" became "Verify screenshot shows HUD elements" — and was ticked
        in the same edit. The screenshot showed an empty sky with a hotbar. The
        agent had not met the bar; it had lowered the bar to where it stood.

        This is the S5/S9 failure with the numbers filed off: grading the
        process instead of the symptom. It is also the one form of that failure
        a harness can actually see, because the plan is a file on disk and the
        previous wording is still in memory. Rewriting a plan is legitimate and
        even encouraged — so the rail fires only on the specific shape of
        moving a goalpost: an unticked item vanishes, and a NEARLY-identical
        item appears already ticked.
        """
        if "plan" not in path.replace("\\", "/").lower():
            return None
        previous, self._plan_items = self._plan_items, self._read_plan_items()
        if previous is None or self._goalpost_nudged:
            return None
        gone = [t for t, done in previous.items() if not done and t not in self._plan_items]
        fresh = [t for t, done in self._plan_items.items() if done and t not in previous]
        moved: list[tuple[str, str]] = []
        for old in gone:
            for new in fresh:
                # Compare the REQUIREMENT, not the status annotation. Live
                # 2026-07-25 this fired on a legitimate update — "(FAILS —
                # raycast doesn't hit terrain)" becoming "(PASS — downward
                # fallback works)" on an item that genuinely started passing —
                # because the trailing note changed while the requirement did
                # not. The harness ASKS for those annotations elsewhere, so
                # flagging them made the rail cry wolf on honest bookkeeping.
                if _requirement(old) == _requirement(new):
                    continue
                ratio = difflib.SequenceMatcher(
                    None, _requirement(old), _requirement(new)
                ).ratio()
                if 0.6 <= ratio < 1.0:
                    moved.append((old, new))
                    break
        if not moved:
            return None
        self._goalpost_nudged = True
        old, new = moved[0]
        return (
            f'[harness] You changed the plan item "{old}" to "{new}" and ticked '
            "it in the same edit. That is moving the goalpost: the item now "
            "describes what you achieved instead of what was required. Restore "
            "the original wording and leave it UNTICKED until it is genuinely "
            "met. If you believe the original bar was wrong or impossible, say "
            "so explicitly and leave it unticked with that reason — never "
            "quietly reword it."
        )

    def _refill_nudge_budgets(self) -> None:
        """Genuine progress restores the harness's patience.

        `_plan_nudges_left` only ever counted DOWN. That is right for a stuck
        agent — nagging a wedged model forever is noise — but it is wrong for a
        long run, because the budget is spent globally while the failure it
        guards against is episodic. Recorded near-miss (S9, run 7): the agent
        ruminated for 6.5 minutes, the 2 plan nudges were already gone, and the
        loop was ONE reply away from quietly ending at step 17 of 300 with the
        whole budget unspent. Nothing would have looked wrong.

        A run that is completing plan items is not the run that guard was built
        to stop. So: every time an item is genuinely ticked — which the
        plan-truth and goalpost rails already police, so it is not a free claim
        — the budget goes back. Bounded refills, so a plan being ticked and
        unticked in a loop cannot buy infinite patience.
        """
        if self._nudge_refills_left <= 0:
            return
        if self._plan_nudges_left >= _PLAN_NUDGE_BUDGET:
            return  # nothing spent; don't burn a refill
        self._nudge_refills_left -= 1
        self._plan_nudges_left = _PLAN_NUDGE_BUDGET
        self._trace("nudge_refill", remaining_refills=self._nudge_refills_left)

    def _checkpoint_ticks(self, path: str) -> None:
        """Take a restore point when a plan item is newly ticked.

        Keeps its OWN copy of the previous checkbox state rather than sharing
        `_plan_items` with `_goalpost_nudge`: that rail returns early in several
        cases, and a restore point that silently stops being taken because
        another rail short-circuited is worse than none. The duplicated read is
        one small file, only on a write to the plan.
        """
        if "plan" not in path.replace("\\", "/").lower():
            return
        previous, self._ckpt_items = self._ckpt_items, self._read_plan_items()
        if previous is None:
            return  # first sighting: nothing to diff against

        # Count ticks rather than matching item TEXT. Live miss, 2026-07-26:
        # the agent does not merely flip `[ ]` to `[x]` — it REWRITES the line
        # as it ticks it ("Fix minY. Measured: feetY is..." became "Fix minY -
        # already done (walking passes)"). Matching on exact text therefore saw
        # a brand-new item rather than a completed one, `newly` came back empty,
        # and no restore point was ever taken. Rewording while ticking is the
        # normal case, not the edge case.
        #
        # A rising tick COUNT survives any rewording. The goalpost rail already
        # polices the dishonest version of this (an unticked item vanishing while
        # a near-identical ticked one appears), so a cheap file copy on a
        # false positive here costs nothing.
        was = sum(1 for done in previous.values() if done)
        now = sum(1 for done in self._ckpt_items.values() if done)
        if now <= was:
            return
        self._refill_nudge_budgets()
        from . import checkpoints
        # Prefer the real wording when the text DID survive; fall back to a count.
        newly = [t for t, done in self._ckpt_items.items() if done and previous.get(t) is False]
        gained = now - was
        if newly:
            label = newly[0] if len(newly) == 1 else f"{newly[0]} (+{len(newly) - 1} more)"
        else:
            label = f"{gained} plan item{'s' if gained > 1 else ''} completed"
        if dest := checkpoints.checkpoint(self.cfg, label):
            self._trace("checkpoint", name=dest.name, label=label)

    def _read_plan_items(self) -> dict[str, bool]:
        """{item text -> ticked}. Empty dict if there is no plan."""
        try:
            text = (self.cfg.workspace / ".duende" / "PLAN.md").read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            return {}
        items: dict[str, bool] = {}
        for line in text.splitlines():
            stripped = line.strip()
            low = stripped.lower()
            if low.startswith("- [x]") or low.startswith("- [ ]"):
                items[stripped[5:].strip()] = low.startswith("- [x]")
        return items

    def _file_exists_anywhere(self, candidate: str) -> bool:
        """Does this plan-mentioned file exist, at that path OR under any other?

        Match by basename as well as exact path, because a plan is written
        before the layout is settled: T19's plan said `world.js` while the code
        that shipped lived at `src/world.js`. Flagging that as missing work
        would be a false alarm about a file the agent genuinely wrote — and a
        rail that cries wolf gets ignored, which is worse than no rail.
        """
        if (self.cfg.workspace / candidate).exists():
            return True
        from .tools.fs import JUNK_DIRS  # late: shared skip-list, one source

        target = Path(candidate).name.lower()
        for root, dirs, files in os.walk(self.cfg.workspace):
            dirs[:] = [d for d in dirs if d not in JUNK_DIRS]
            if any(f.lower() == target for f in files):
                return True
        return False

    def _plan_truth_nudge(self, path: str) -> str | None:
        """A ticked checkbox that names a file which does not exist is a lie.

        Live 2026-07-25 (T19, minute 2): the agent's very first PLAN.md arrived
        with five boxes ALREADY ticked — "Create index.html", "Create world.js",
        "Create player.js", "Create game.js", "Write README.md" — while the
        workspace contained nothing but the prompt. One `write_file` had run,
        and it was the plan itself.

        Nothing was broken yet, which is exactly why it matters. PLAN.md is the
        lifeline: it is re-injected verbatim after a compaction and into the
        next session's system prompt. A pre-ticked plan is a confabulation with
        a delayed fuse — hours later a resume reads "world.js: done" for a file
        that never existed, and skips it.

        The harness never has to trust the model here either: it can just look
        at the disk. Same principle as `_claim_nudge` (every command is
        recorded) and `context.force_files_section()` (never ask the model what
        it changed).
        """
        if "plan" not in path.replace("\\", "/").lower():
            return None
        try:
            text = (self.cfg.workspace / ".duende" / "PLAN.md").read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            return None
        missing: list[str] = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped.lower().startswith("- [x]"):
                continue
            for stem, ext in _FILE_TOKEN.findall(stripped):
                if not any(c.isalpha() for c in stem):
                    continue
                candidate = f"{stem}.{ext}".strip("`'\"(),")
                if candidate.lower().endswith("plan.md"):
                    continue  # the plan itself always exists by now
                if not self._file_exists_anywhere(candidate):
                    missing.append(candidate)
        missing = list(dict.fromkeys(missing))[:6]
        if not missing or self._plan_truth_nudged:
            return None
        self._plan_truth_nudged = True
        return (
            "[harness] Your PLAN.md ticks items that name files which do NOT "
            "exist on disk: " + ", ".join(missing) + ". A checkbox is a record "
            "of what is DONE, not what you intend to do — and the plan is what "
            "you (or a later session) will trust after a compaction, so a "
            "wrong tick becomes a step silently skipped hours from now. Untick "
            "those boxes now, then tick each one only once the file exists and "
            "you have seen it work."
        )

    def _loop_nudge(self, command: str, ok: bool, output: str) -> str | None:
        norm = " ".join(command.split())
        if not norm:
            return None
        # A command that "succeeds" with a nonzero exit code is a failure to
        # the model even though the tool ran fine — run_command reports exit
        # codes inline rather than raising (shell.py), so parse them here.
        failed = (
            (not ok)
            or bool(_NONZERO_EXIT.search(output))
            or bool(_REPORTED_FAILURE.search(output))
        )
        if not failed:
            self._cmd_fails.pop(norm, None)
            return None
        # Count per DISTINCT failure, not per invocation. Re-running the test
        # suite while fixing a list of separate bugs is correct behaviour, and it
        # fired three false strikes in one live run (2026-07-24) because only the
        # command text was compared. A new error message means progress; the same
        # error message again means a loop.
        seen = self._cmd_fails.setdefault(norm, {})
        fp = _fingerprint(output)
        streak = seen.get(fp, 0) + 1
        seen[fp] = streak
        if streak == 3:
            return (
                "[harness] That command has now failed with the SAME error 3 "
                "times this turn — nothing you changed affected it. Stop and "
                "re-read the "
                "LAST error output word by word, state a new hypothesis in one "
                "sentence, and either fix the actual cause or check your skills "
                "(use_skill) for guidance before retrying."
            )
        if streak == 5:
            return (
                "[harness] That identical failure has now happened 5 times. Do "
                "NOT run it again "
                "this turn. Take a genuinely different approach, or stop and "
                "report the blocker to the user with what you learned so far."
            )
        return None

    def _plan_nudge(self, path: str) -> str | None:
        p = path.replace("\\", "/")
        if p.startswith(".duende/"):
            if "plan" in p.lower():
                self._mutations_since_plan = 0
            return None  # bookkeeping files are not project progress
        self._mutations_since_plan += 1
        if self._mutations_since_plan < self.cfg.plan_nudge_every:
            return None
        if not (self.cfg.workspace / ".duende" / "PLAN.md").is_file():
            return None
        self._mutations_since_plan = 0
        return (
            "[harness] You have edited many files without updating "
            ".duende/PLAN.md. Update its checkboxes NOW to reflect what is "
            "actually done (one small edit), then continue — the plan is your "
            "lifeline across context compactions and restarts. If it no longer "
            "matches the work, rewrite it."
        )

    def _detect_leak(self, reply: ChatReply) -> str | None:
        """Tool-call syntax leaked into content = parser missed it; nudge once.

        Two shapes seen live: the wrapped form (<tool_call>/"tool_call") and
        bare pseudo-calls like `read_file(path="x")` as the ANSWER (qwen3:4b
        post-compaction, 2026-07-19) — the model narrates a call instead of
        making one, then the turn would end with the task unfinished.
        """
        text = reply.content or ""
        # Three shapes seen live: Qwen's <tool_call>, a JSON "tool_call"
        # key, and (2026-07-25, T19) XML-style </parameter></function>
        # fragments bleeding into the content channel.
        wrapped = (
            "<tool_call>" in text
            or '"tool_call"' in text
            or "</function>" in text
            or "</parameter>" in text
        )
        # line-anchored: a summary MENTIONING run_command(...) mid-sentence is fine
        bare = re.search(
            r"^\s*(?:%s)\s*\(" % "|".join(map(re.escape, self._tools)),
            text,
            re.MULTILINE,
        )
        if wrapped or bare:
            return (
                "[harness] Your tool call was emitted as plain text and was NOT "
                "executed. Use the native tool-calling mechanism, one tool per step."
            )
        return None
