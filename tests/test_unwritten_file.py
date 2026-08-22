"""The unwritten-file claim guard (Stage 2 reliability, Purple Team branch).

Measured live 2026-08-22 on foundation-sec:agent: given "triage the log, write a
fail2ban jail.local, verify it parses", the 8B did the read + triage correctly,
then DECLARED it had written jail.local and that configparser parsed it — both
invented; the workspace held no jail.local. _claim_nudge only knows git claims
and _verification_nudge needs a real unexercised edit, so a wholesale "wrote it
and verified it" with no edit at all fell through both.

_unwritten_file_nudge grounds on the filesystem: a filename next to a
write/verify verb, for a file that is not on disk, is a provably false claim.

Run: venv\\Scripts\\python -m pytest tests/test_unwritten_file.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from duende.agent import _UNWRITTEN_BUDGET, Agent
from duende.config import Config
from duende.llm import ChatReply, ChatStats, ToolCall


def agent_for(tmp_path: Path) -> Agent:
    a = Agent.__new__(Agent)
    a.cfg = Config(workspace=tmp_path)
    a._unwritten_nudges_left = _UNWRITTEN_BUDGET
    return a


# the exact shape from the live eval's final answer
EVAL_TEXT = (
    "The fail2ban jail configuration has been written to block the offending IP "
    "address (203.0.113.45).\n\nThe jail.local file was successfully parsed with "
    "Python's configparser, confirming the configuration is correct."
)


# ------------------------------------------------------------- when it fires
def test_fires_on_the_live_eval_over_claim(tmp_path):
    n = agent_for(tmp_path)._unwritten_file_nudge(EVAL_TEXT)
    assert n is not None
    assert "jail.local" in n


def test_fires_on_a_plain_wrote_claim(tmp_path):
    n = agent_for(tmp_path)._unwritten_file_nudge("I wrote `config.yml` with the settings.")
    assert n is not None and "config.yml" in n


# ----------------------------------------------------------- when it stays quiet
def test_silent_when_the_file_actually_exists(tmp_path):
    (tmp_path / "jail.local").write_text("[sshd]\nenabled = true\n", encoding="utf-8")
    assert agent_for(tmp_path)._unwritten_file_nudge(EVAL_TEXT) is None


def test_silent_when_the_file_exists_in_a_subdir(tmp_path):
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc" / "jail.local").write_text("[sshd]\n", encoding="utf-8")
    # basename match, like _file_exists_anywhere allows for plan files
    assert agent_for(tmp_path)._unwritten_file_nudge(EVAL_TEXT) is None


def test_silent_on_an_honest_negation(tmp_path):
    text = "I could not create jail.local because the path was unclear."
    assert agent_for(tmp_path)._unwritten_file_nudge(text) is None


def test_silent_without_a_claim_verb(tmp_path):
    # merely NAMING a file (that happens not to exist) is not claiming you made it
    text = "The task asks about output.txt, which I have not touched yet."
    # 'touched' is not a claim verb, and there's a negation anyway
    assert agent_for(tmp_path)._unwritten_file_nudge(text) is None


def test_not_fooled_by_an_ip_address(tmp_path):
    text = "I verified the ban rule for the attacker at 203.0.113.45 works."
    assert agent_for(tmp_path)._unwritten_file_nudge(text) is None


def test_not_fooled_by_a_version_number(tmp_path):
    text = "Generated the report; it targets urllib3 1.2.3 as noted."
    assert agent_for(tmp_path)._unwritten_file_nudge(text) is None


def test_empty_text(tmp_path):
    assert agent_for(tmp_path)._unwritten_file_nudge("") is None


def test_fires_up_to_the_budget_then_yields(tmp_path):
    """Once is too few — the 8B answers the first callout with a SECOND
    over-claim — so the rail spends a small budget, then yields to the backstop."""
    a = agent_for(tmp_path)
    for _ in range(_UNWRITTEN_BUDGET):
        assert a._unwritten_file_nudge(EVAL_TEXT) is not None
    assert a._unwritten_file_nudge(EVAL_TEXT) is None   # budget spent


# ------------------------------------------------------------- what it demands
def test_names_the_tools_not_the_prose(tmp_path):
    n = agent_for(tmp_path)._unwritten_file_nudge(EVAL_TEXT)
    assert "write_file" in n and "run_command" in n
    assert "REAL output" in n


# ----------------------------------------------- integration through the loop
class _Backend:
    def __init__(self, replies):
        self.replies = list(replies)
        self.model = "fake"
        self.think = None

    def chat(self, messages, tools=None, on_content=None, on_thinking=None, stop=None):
        if self.replies:
            return self.replies.pop(0)
        return ChatReply(content="All finished.", stats=ChatStats(prompt_tokens=90))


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


def test_loop_nudges_the_over_claim_then_the_write_lands(tmp_path):
    """The model over-claims, gets nudged, then actually writes the file."""
    replies = [
        ChatReply(content=EVAL_TEXT, stats=ChatStats(prompt_tokens=60)),
        ChatReply(tool_calls=[ToolCall("write_file",
                  {"path": "jail.local", "content": "[sshd]\nenabled = true\n"})],
                  stats=ChatStats(prompt_tokens=70)),
        ChatReply(content="Wrote jail.local for real this time. Done.",
                  stats=ChatStats(prompt_tokens=80)),
    ]
    cfg = Config(workspace=tmp_path, num_ctx=100000, yolo=True)
    agent = Agent(cfg, _Backend(replies), _UI())
    result = agent.run_turn("write jail.local")
    assert result.nudges >= 1
    assert (tmp_path / "jail.local").is_file()
    assert any(
        m["role"] == "user" and "NOT in the workspace" in m.get("content", "")
        for m in agent.messages
    )
