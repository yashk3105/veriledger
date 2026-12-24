"""The connection to the claude program, with a stand-in for it. No model, no network."""

import json
import sys

import pytest

from veriledger.claude import LimitReached, ProviderError, Reader, objects


@pytest.fixture
def program(tmp_path, monkeypatch):
    """Writes a stand-in that keeps what it was given and prints what the test wants."""
    root = tmp_path / "root"
    root.mkdir()

    got = tmp_path / "got"

    def make(prints: str, code: int = 0) -> Reader:
        path = tmp_path / "claude"
        path.write_text(
            f"#!{sys.executable}\nimport json, os, sys\n"
            f"json.dump([sys.argv[1:], dict(os.environ), sys.stdin.read(), os.getcwd()], open({str(got)!r}, 'w'))\n"
            f"print({prints!r})\nsys.exit({code})\n"
        )
        path.chmod(0o755)
        monkeypatch.setenv("VERILEDGER_CLAUDE", str(path))
        return Reader("m")

    make.root, make.got = root, got
    return make


def reply(text, **more):
    return json.dumps({"result": text, "modelUsage": {"m": {"inputTokens": 5, "outputTokens": 2}}} | more)


def test_it_reads_one_folder_and_gets_no_secrets(program, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k" * 20)
    monkeypatch.setenv("SEC_USER_AGENT", "someone")
    reader = program(reply('Here: [{"id": 1, "verdict": "right"}]'))
    assert reader.ask("the task", program.root) == [{"id": 1, "verdict": "right"}]
    assert (reader.calls, reader.tokens) == (1, 7)
    arguments, environment, prompt, folder = json.loads(program.got.read_text())
    assert arguments[arguments.index("--tools") + 1] == "Read,Grep,Glob"
    assert (
        arguments[arguments.index("--setting-sources") + 1] == "" and "--no-session-persistence" in arguments
    )
    assert not {"ANTHROPIC_API_KEY", "SEC_USER_AGENT"} & set(environment)
    assert prompt == "the task" and folder.endswith("/root")


@pytest.mark.parametrize(
    "prints, code, error, said",
    [
        (reply("You've hit your session limit", is_error=True), 1, LimitReached, "limit"),
        ("You have hit your weekly limit", 1, LimitReached, "limit"),
        (reply("Not logged in", is_error=True), 1, ProviderError, "Not logged in"),
        (reply("I can't help."), 0, ProviderError, "no list"),
        ("", 0, ProviderError, "nothing was printed"),
        ("cannot open /Users/someone/x for a@b.example", 1, ProviderError, "cannot open ~/x for [e-mail]"),
    ],
)
def test_every_failure_has_a_plain_reason(program, prints, code, error, said):
    with pytest.raises(error, match=".*") as caught:
        program(prints, code).ask("x", program.root)
    assert said in str(caught.value) and type(caught.value) is error


def test_a_missing_program_is_said(monkeypatch, tmp_path):
    monkeypatch.setenv("VERILEDGER_CLAUDE", str(tmp_path / "nowhere"))
    with pytest.raises(ProviderError, match="is it installed"):
        Reader("m").ask("x", tmp_path)


def test_a_cut_answer_keeps_its_whole_parts():
    assert [one["id"] for one in objects('[{"id": 1}, {"id": 2, "why": "a {b}"}, {"id": 3, "wh')] == [1, 2]
