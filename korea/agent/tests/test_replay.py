"""Replay CLI tests: template runner only, dry-run outbox, no network, no real model."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from korea.agent.__main__ import main
from korea.agent.replay import ReplayError, run_replay

PERSONA = Path(__file__).resolve().parents[2] / "fixtures" / "persona"


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("OPENAI_API_KEY", "KAKAO_ACCESS_TOKEN", "LANGSMITH_API_KEY"):
        monkeypatch.delenv(k, raising=False)


def test_template_replay_writes_all_outputs(tmp_path):
    out = tmp_path / "out"
    summary = run_replay(PERSONA, tmp_path / "a.sqlite3", out)
    for name in ("trace.jsonl", "decisions.json", "tree.json", "outbox.jsonl", "run.json"):
        assert (out / name).exists(), name
    run = json.loads((out / "run.json").read_text(encoding="utf-8"))
    assert run["counts"] == {"act": 14, "silent": 15, "hold": 1}   # eight of the acts are the chat answers e18..e26, e30, e31
    assert run["approval_resolutions"] == {"approved": 2, "edited": 0, "rejected": 1, "send_unknown": 0, "superseded": 0}
    assert run["model"] == ""
    assert run["runner"] == "template" and run["events"] == "events.jsonl" and run["langsmith"] is False
    assert run["started"] and run["finished"] and "deepagents" in run
    assert summary["counts"] == run["counts"]
    box = lines(out / "outbox.jsonl")
    assert [b["event_ref"] for b in box] == ["e06", "e15:prep:file:calendar.ics#1"]
    assert json.loads((out / "decisions.json").read_text(encoding="utf-8"))
    assert "nodes" in json.loads((out / "tree.json").read_text(encoding="utf-8"))


def test_replay_prints_the_glasses_view_of_each_photo_answer(tmp_path, capsys):
    run_replay(PERSONA, tmp_path / "a.sqlite3", tmp_path / "out")
    shown = [x for x in capsys.readouterr().out.splitlines() if x.startswith("glasses: ")]
    assert shown[0] == "glasses: ⏳ 흑미 주먹밥 안내문 기간 | 휴대폰에 메뉴 8개 정리" and len(shown) == 5   # the glasses events e18, e20, e21, e24, e26 (e25 is a phone photo)


def test_existing_db_requires_fresh(tmp_path):
    db = tmp_path / "a.sqlite3"
    run_replay(PERSONA, db, tmp_path / "o1")
    with pytest.raises(ReplayError):
        run_replay(PERSONA, db, tmp_path / "o2")
    assert main(["replay", "--persona", str(PERSONA), "--db", str(db), "--out", str(tmp_path / "o3")]) == 2
    assert not (tmp_path / "o3").exists()


def test_fresh_replaces_db(tmp_path):
    db = tmp_path / "a.sqlite3"
    first = run_replay(PERSONA, db, tmp_path / "o1")
    second = run_replay(PERSONA, db, tmp_path / "o2", fresh=True)
    assert first["counts"] == second["counts"]
    assert len(json.loads((tmp_path / "o2" / "decisions.json").read_text(encoding="utf-8"))) == \
        len(json.loads((tmp_path / "o1" / "decisions.json").read_text(encoding="utf-8")))


def test_approve_override_changes_outbox(tmp_path):
    out = tmp_path / "o"
    summary = run_replay(PERSONA, tmp_path / "a.sqlite3", out, approvals={"e07": "reject", "e16": "reject"})
    assert (out / "outbox.jsonl").read_text(encoding="utf-8").strip() == ""
    assert summary["approvals"] == {"e07": "reject", "e16": "reject"}
    with pytest.raises(ReplayError):
        run_replay(PERSONA, tmp_path / "b.sqlite3", tmp_path / "o2", approvals={"e99": "reject"})


def test_deep_runner_requires_model_and_key(tmp_path):
    db, out = tmp_path / "a.sqlite3", tmp_path / "o"
    base = ["replay", "--persona", str(PERSONA), "--db", str(db), "--out", str(out), "--runner", "deep"]
    assert main(base) == 2
    assert main(base + ["--model", "openai:gpt-x"]) == 2
    assert not db.exists() and not out.exists()


def test_send_kakao_without_token_exits(tmp_path):
    db, out = tmp_path / "a.sqlite3", tmp_path / "o"
    assert main(["replay", "--persona", str(PERSONA), "--db", str(db), "--out", str(out), "--send-kakao"]) == 2
    assert not db.exists() and not out.exists()


def test_cli_main_runs_template(tmp_path, capsys):
    code = main(["replay", "--persona", str(PERSONA), "--db", str(tmp_path / "a.sqlite3"),
                 "--out", str(tmp_path / "o"), "--approve", "e07=approve", "--fresh"])
    assert code == 0
    out = capsys.readouterr().out
    assert "e06" in out and "reason_code" in out and "tracing" in out.lower()
    assert (tmp_path / "o" / "trace.jsonl").exists()


def test_fresh_refuses_non_sqlite_and_directory(tmp_path):
    txt = tmp_path / "notes.txt"
    txt.write_text("keep me", encoding="utf-8")
    args = ["replay", "--persona", str(PERSONA), "--out", str(tmp_path / "o"), "--fresh"]
    assert main(args + ["--db", str(txt)]) == 2
    assert txt.read_text(encoding="utf-8") == "keep me"
    assert main(args + ["--db", str(tmp_path)]) == 2
    assert not (tmp_path / "o").exists()


def test_out_must_not_be_persona_dir(tmp_path):
    assert main(["replay", "--persona", str(PERSONA), "--db", str(tmp_path / "a.sqlite3"), "--out", str(PERSONA)]) == 2
    assert not (tmp_path / "a.sqlite3").exists()


# ---- offline guarantees -------------------------------------------------------------------------
ONLINE_SETTINGS = ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGSMITH_ENDPOINT", "LANGSMITH_PROJECT",
                   "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING", "LANGCHAIN_API_KEY", "LANGCHAIN_ENDPOINT",
                   "LANGCHAIN_PROJECT", "OPENAI_API_KEY", "KAKAO_ACCESS_TOKEN")


def test_no_tracing_or_credential_variable_reaches_a_test():
    import os
    from langsmith import utils
    assert not [k for k in ONLINE_SETTINGS if k in os.environ]
    assert not utils.tracing_is_enabled()


def test_offline_child_environment_strips_tracing_and_token_variables():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
    from offline_environment import offline_environment
    source = {name: "artificial-canary" for name in ONLINE_SETTINGS}
    source.update(PATH="safe-path", langsmith_api_key="artificial-lower")
    clean = offline_environment(source)
    assert clean == {"PATH": "safe-path", "MODUS_PROVIDER": "offline", "PYTHON_DOTENV_DISABLED": "1"}
    assert source["LANGSMITH_API_KEY"] == "artificial-canary"  # the caller's mapping is untouched


# ---- review fixes ---------------------------------------------------------------------------------
def test_deep_replay_survives_a_model_server_that_went_away(tmp_path, monkeypatch, capsys):
    from korea.agent import replay
    from korea.agent.tests.test_agent import FakeToolModel, fails
    model = FakeToolModel(messages=(fails(ConnectionError) for _ in range(100)))
    monkeypatch.setattr(replay, "_check_model", lambda runner, spec: None)  # no Ollama/OpenAI here
    monkeypatch.setattr(replay, "make_model", lambda spec: model)
    out = tmp_path / "out"
    summary = run_replay(PERSONA, tmp_path / "a.sqlite3", out, runner="deep", model="ollama:fake")
    for name in ("trace.jsonl", "decisions.json", "tree.json", "outbox.jsonl", "run.json"):
        assert (out / name).exists(), name
    trace = lines(out / "trace.jsonl")
    e04 = [x for x in trace if x["event_id"] == "e04"][-1]
    assert (e04["decision"], e04["reason_code"], e04["agent_error"]) == ("hold", "agent_error", "ConnectionError")
    assert {x["event_id"] for x in trace} >= {"e13", "e14"}  # the timeline ran to the end
    acts = [x for x in trace if x["decision"] == "act" and x["type"] not in ("approval", "chat_message")]
    # the prep note is model-written now: no model, no note; the only acts are the code floor under the two allergy matches
    assert [(x["event_id"], x["reason_code"], x["allergy_floor"]) for x in acts] == [
        ("e06", "allergy_match", "hold/agent_error"), ("e09", "allergy_match", "hold/agent_error")]
    chat = [x for x in trace if x["type"] == "chat_message"]  # the code answers to the photos need no model
    photos = [x for x in chat if x["event_id"] not in ("e30", "e31")]
    assert [x["event_id"] for x in photos] == ["e18", "e20", "e21", "e24", "e25", "e26"] and {x["reason_code"] for x in photos} == {"query_answer"}
    questions = [x for x in chat if x["event_id"] in ("e30", "e31")]  # the text questions need the model: a hold, error type only
    assert [(x["event_id"], x["decision"], x["reason_code"], x["agent_error"]) for x in questions] == [
        ("e30", "hold", "agent_error", "ConnectionError"), ("e31", "hold", "agent_error", "ConnectionError")]
    note = [x for x in trace if x["event_id"] == "e15:prep:file:calendar.ics#1"][-1]
    assert (note["decision"], note["reason_code"], note["agent_error"]) == ("hold", "agent_error", "ConnectionError")
    assert [x["event_ref"] for x in lines(out / "outbox.jsonl")] == ["e06"]  # the person approved that code card (e07)
    assert "scripted model failure" not in (out / "trace.jsonl").read_text(encoding="utf-8")


def test_approval_resolutions_count_ambiguous_sends(tmp_path):
    run = run_replay(PERSONA, tmp_path / "a.sqlite3", tmp_path / "o")
    assert run["approval_resolutions"] == {"approved": 2, "edited": 0, "rejected": 1, "send_unknown": 0, "superseded": 0}


@pytest.mark.parametrize("env, on, project", [
    ({}, False, None),
    ({"LANGSMITH_API_KEY": "artificial"}, True, "modus-health-agent"),
    ({"LANGCHAIN_API_KEY": "artificial", "LANGCHAIN_PROJECT": "legacy-project"}, True, "legacy-project"),
    ({"LANGCHAIN_TRACING_V2": "true"}, True, "modus-health-agent"),
    ({"LANGCHAIN_TRACING_V2": "false"}, False, None),
])
def test_langsmith_status_detects_legacy_langchain_variables(monkeypatch, env, on, project):
    import os
    from korea.agent import replay
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert replay._langsmith(trace=True) is on
    assert os.environ.get("LANGSMITH_PROJECT") == project


def test_explicit_tracing_off_is_respected(monkeypatch):
    import os
    from korea.agent import replay
    monkeypatch.setenv("LANGSMITH_API_KEY", "x")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    assert replay._langsmith(trace=True) is False
    assert os.environ["LANGSMITH_TRACING"] == "false"
    assert "LANGSMITH_PROJECT" not in os.environ and "LANGSMITH_HIDE_INPUTS" not in os.environ
    monkeypatch.delenv("LANGSMITH_TRACING")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "0")  # any value but true is an off switch
    assert replay._langsmith(trace=True) is False and "LANGSMITH_TRACING" not in os.environ


def test_tracing_needs_the_trace_flag(monkeypatch, tmp_path, capsys):
    import os
    from korea.agent import replay
    from korea.agent.__main__ import build_parser
    monkeypatch.setenv("LANGSMITH_API_KEY", "x")
    assert replay._langsmith() is False and "LANGSMITH_TRACING" not in os.environ  # a key alone is not consent
    assert replay._langsmith(trace=True) is True and os.environ["LANGSMITH_TRACING"] == "true"
    del os.environ["LANGSMITH_TRACING"]  # not monkeypatch.delenv: its undo would put "true" back after the cleanup
    monkeypatch.setenv("LANGSMITH_TRACING", "true")  # a flag exported in the shell is not consent either
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    assert replay._langsmith() is False
    assert (os.environ["LANGSMITH_TRACING"], os.environ["LANGCHAIN_TRACING_V2"]) == ("false", "false")
    del os.environ["LANGSMITH_TRACING"], os.environ["LANGCHAIN_TRACING_V2"]
    args = build_parser().parse_args(["replay", "--persona", str(PERSONA)])
    assert args.trace is False
    assert build_parser().parse_args(["replay", "--persona", str(PERSONA), "--trace"]).trace is True
    run = run_replay(PERSONA, tmp_path / "a.sqlite3", tmp_path / "o")  # no flag: off, and the run says so
    assert run["langsmith"] is False and "LANGSMITH_TRACING" not in os.environ
    assert "LangSmith tracing: off" in capsys.readouterr().out


def test_hide_flags_default_on_outside_the_persona(monkeypatch, tmp_path):
    import os
    from korea.agent import replay
    monkeypatch.setenv("LANGSMITH_API_KEY", "x")
    assert replay._langsmith(trace=True, persona=PERSONA) is True  # the synthetic persona may be shown
    assert "LANGSMITH_HIDE_INPUTS" not in os.environ and "LANGSMITH_HIDE_OUTPUTS" not in os.environ
    assert replay._langsmith(trace=True, persona=tmp_path) is True
    assert (os.environ["LANGSMITH_HIDE_INPUTS"], os.environ["LANGSMITH_HIDE_OUTPUTS"]) == ("true", "true")
    monkeypatch.setenv("LANGSMITH_HIDE_INPUTS", "false")  # a person's own choice stays
    replay._langsmith(trace=True, persona=tmp_path)
    assert os.environ["LANGSMITH_HIDE_INPUTS"] == "false"
