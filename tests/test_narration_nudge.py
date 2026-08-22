"""The narration nudge (Stage 2 of the Purple Team branch).

Measured 2026-08-21 on foundation-sec:agent: on a reasoning-heavy security
prompt the 8B writes out the shell command it WOULD run — often in a code
fence — then stops without a tool call, and goes on to narrate output it never
obtained. The salvage parser (test_fallback_parser) recovers JSON-shaped calls
the runtime missed; this nudge catches the other half — a bare command in prose
that was never a structured call — and pushes the model to actually run it.

It fires EARLY (strikes 1-2, before the generic no-action backstop) but only on
two signals together: first-person intent to act AND a visible command. That
pairing is what keeps a legitimate final summary which merely mentions a command
("you can run pytest") from being nudged.

Run: venv\\Scripts\\python -m pytest tests/test_narration_nudge.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.agent import _NO_ACTION_STRIKES, Agent
from duende.config import Config
from duende.llm import ChatReply, ChatStats, ToolCall


def agent_for(tmp_path: Path, strikes: int = 1) -> Agent:
    a = Agent.__new__(Agent)
    a.cfg = Config(workspace=tmp_path)
    a._no_action_replies = strikes
    return a


NARRATION = "Let me run `grep 'Failed password' auth.log` to count the attempts."


# ----------------------------------------------------------- when it fires
def test_fires_on_intent_plus_a_command(tmp_path):
    assert agent_for(tmp_path, 1)._narration_nudge(NARRATION) is not None


def test_fires_on_a_shell_fenced_block(tmp_path):
    text = "I'll check the log now:\n```bash\nsort auth.log | uniq -c\n```"
    assert agent_for(tmp_path, 1)._narration_nudge(text) is not None


def test_fires_on_a_powershell_command(tmp_path):
    text = "Next I will scan the events:\n`Select-String -Path app.log 'ERROR'`"
    assert agent_for(tmp_path, 2)._narration_nudge(text) is not None


# --------------------------------------------------------- when it stays quiet
def test_silent_without_first_person_intent(tmp_path):
    """A final summary that MENTIONS a command is not narrating an unrun step."""
    text = "All hardened. You can run `pytest` to confirm the config parses."
    assert agent_for(tmp_path, 1)._narration_nudge(text) is None


def test_silent_with_intent_but_no_command(tmp_path):
    text = "Let me think about which log matters most before I touch anything."
    assert agent_for(tmp_path, 1)._narration_nudge(text) is None


def test_silent_before_the_first_strike(tmp_path):
    """Strike 0 never reaches this rail in the loop; guard it anyway."""
    assert agent_for(tmp_path, 0)._narration_nudge(NARRATION) is None


def test_silent_at_and_past_the_backstop_strike(tmp_path):
    """From _NO_ACTION_STRIKES on, the generic no-action backstop takes over."""
    assert agent_for(tmp_path, _NO_ACTION_STRIKES)._narration_nudge(NARRATION) is None
    assert agent_for(tmp_path, _NO_ACTION_STRIKES + 2)._narration_nudge(NARRATION) is None


def test_silent_on_empty_text(tmp_path):
    assert agent_for(tmp_path, 1)._narration_nudge("") is None


# ------------------------------------------------------------- what it demands
def test_demands_exactly_one_tool_call(tmp_path):
    n = agent_for(tmp_path, 1)._narration_nudge(NARRATION)
    assert "ONE tool" in n
    assert "run_command" in n


def test_forbids_imagined_output(tmp_path):
    """The compounding failure was narrating output it never obtained."""
    n = agent_for(tmp_path, 1)._narration_nudge(NARRATION)
    assert "REAL output" in n
    assert "imagined" in n.lower()


def test_rail_does_not_encode_this_runs_answer(tmp_path):
    """Method, not this bug — must transfer to any command, any task."""
    n = agent_for(tmp_path, 1)._narration_nudge(NARRATION).lower()
    for leak in ("failed password", "auth.log", "grep", "fail2ban"):
        assert leak not in n, f"rail leaked a specific answer: {leak}"


# ------------------------------------------------- integration through the loop
class _Backend:
    def __init__(self, replies):
        self.replies = list(replies)
        self.model = "fake"
        self.think = None

    def chat(self, messages, tools=None, on_content=None, on_thinking=None, stop=None):
        return self.replies.pop(0)


class _UI:
    def on_request_start(self): pass
    def on_thinking(self, piece): pass
    def on_content(self, piece): pass
    def on_tool_start(self, name, args): pass
    def on_tool_progress(self, line): pass
    def on_tool_result(self, name, result, ok): pass
    def ask_permission(self, req):
        from duende.permissions import PermissionDecision
        return PermissionDecision(True)
    def on_iteration(self, i, prompt_tokens, num_ctx): pass
    def on_compact_start(self): pass
    def on_compact(self, note_path, fill_before): pass


def test_loop_nudges_a_narrated_command_then_accepts_the_run(tmp_path):
    (tmp_path / "auth.log").write_text("Failed password for root\n", encoding="utf-8")
    replies = [
        ChatReply(content=NARRATION, stats=ChatStats(prompt_tokens=50)),
        ChatReply(tool_calls=[ToolCall("run_command",
                  {"command": "type auth.log"})], stats=ChatStats(prompt_tokens=60)),
        ChatReply(content="One failed login for root. Done.",
                  stats=ChatStats(prompt_tokens=70)),
    ]
    cfg = Config(workspace=tmp_path, num_ctx=100000, yolo=True)
    agent = Agent(cfg, _Backend(replies), _UI())
    result = agent.run_turn("triage auth.log")
    assert result.nudges >= 1
    assert any(
        m["role"] == "user" and "did not run it" in m.get("content", "")
        for m in agent.messages
    ), "the narration nudge should have been injected"
    assert result.text.endswith("Done.")
