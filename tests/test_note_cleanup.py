"""Verified dispatch enqueue and exact-source safety at the cleanup mutation boundary."""

import hashlib
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_notes_intake import NOW, note, policy

from notes_intake import main


def accepted(journal, source=None):
    row = journal.prepare(source or note())
    journal.accept(row["capture_id"], {"status": "accepted", "capture_id": row["capture_id"]})
    return journal.rows()[-1]


def proof(row, **changes):
    return {
        "state": "queued",
        "capture_id": row["capture_id"],
        "source_digest": hashlib.sha256(
            json.loads(row["payload"])["raw_text"].encode()
        ).hexdigest(),
        "task": {"table": "tasks", "id": "queued-task"},
        "execution": {"table": "synapse_executions", "id": "committed-execution"},
        **changes,
    }


def test_cleanup_defaults_off_and_preview_never_mutates(tmp_path):
    with main.Journal(tmp_path) as journal:
        row = accepted(journal)

        def forbidden(*args):
            pytest.fail("cleanup mutation was not enabled")

        assert (
            main.cleanup_once(policy(), journal, forbidden, forbidden, forbidden, now=NOW)[
                "deleted"
            ]
            == 0
        )
        result = main.cleanup_once(
            policy(),
            journal,
            lambda _: note(),
            lambda _: proof(row),
            forbidden,
            preview=True,
            now=NOW,
        )
        assert result["eligible"] == 1
        assert result["deleted"] == 0


def test_proof_without_an_execution_log_qualifies(tmp_path):
    with main.Journal(tmp_path) as journal:
        row = accepted(journal)
        task_only = proof(row)
        del task_only["execution"]
        result = main.cleanup_once(
            policy(),
            journal,
            lambda _: note(),
            lambda _: task_only,
            lambda _: pytest.fail("preview deleted"),
            preview=True,
            now=NOW,
        )
        assert result["eligible"] == 1


def test_committed_queue_and_source_delete_once_with_durable_intent(tmp_path):
    calls = []
    with main.Journal(tmp_path) as journal:
        row = accepted(journal)

        def remove(expected):
            state = journal.db.execute(
                "SELECT state FROM cleanup WHERE capture_id=?", (row["capture_id"],)
            ).fetchone()[0]
            assert state == "deleting"
            assert expected == note()
            calls.append(expected["id"])
            return {"state": "deleted", "note_id": expected["id"]}

        result = main.cleanup_once(
            policy(cleanup_enabled=True),
            journal,
            lambda _: note(),
            lambda _: proof(row),
            remove,
            now=NOW,
        )
        assert result["deleted"] == 1
    with main.Journal(tmp_path) as journal:
        main.cleanup_once(
            policy(cleanup_enabled=True),
            journal,
            lambda _: note(),
            lambda _: proof(row),
            remove,
            now=NOW,
        )
    assert calls == ["note-1"]


@pytest.mark.parametrize(
    "changes",
    [
        {"plaintext": "Edited text"},
        {"html": "<div>Edited formatting</div>"},
        {"title": "New title"},
        {"title": "#keep"},
        {"locked": True},
        {"shared": True},
        {"attachments": ["attachment"]},
        {"error": "unreadable"},
        {"folder_id": "elsewhere"},
        {"id": "different-note"},
    ],
)
def test_source_changes_or_protections_prevent_delete(tmp_path, changes):
    with main.Journal(tmp_path) as journal:
        row = accepted(journal)
        result = main.cleanup_once(
            policy(cleanup_enabled=True),
            journal,
            lambda _: note(**changes),
            lambda _: proof(row),
            lambda _: pytest.fail("unsafe delete"),
            now=NOW,
        )
        assert result["deleted"] == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"state": "captured"},
        {"state": "received"},
        {"capture_id": "other"},
        {"source_digest": "wrong"},
        {"state": "filed"},
        {"task": None},
        {"execution": None},
        {"execution": {"table": "tasks", "id": "queued-task"}},
    ],
)
def test_incomplete_or_mismatched_proof_prevents_source_access(tmp_path, changes):
    with main.Journal(tmp_path) as journal:
        row = accepted(journal)
        result = main.cleanup_once(
            policy(cleanup_enabled=True),
            journal,
            lambda _: pytest.fail("invalid proof read source"),
            lambda _: proof(row, **changes),
            lambda _: pytest.fail("invalid proof deleted"),
            now=NOW,
        )
        assert result["deleted"] == 0


def test_protected_id_excluded_before_receipt_or_source_read(tmp_path):
    with main.Journal(tmp_path) as journal:
        accepted(journal, note(id="protected-1"))

        def forbidden(*args):
            pytest.fail("protected source accessed")

        result = main.cleanup_once(
            policy(cleanup_enabled=True), journal, forbidden, forbidden, forbidden, now=NOW
        )
        assert result["deleted"] == 0


def test_lost_delete_response_is_uncertain_and_never_replayed(tmp_path):
    calls = []
    with main.Journal(tmp_path) as journal:
        row = accepted(journal)

        def remove(expected):
            calls.append(expected["id"])
            raise TimeoutError("Deleted but acknowledgement lost")

        result = main.cleanup_once(
            policy(cleanup_enabled=True),
            journal,
            lambda _: note(),
            lambda _: proof(row),
            remove,
            now=NOW,
        )
        assert result["uncertain"] == 1
    with main.Journal(tmp_path) as journal:
        result = main.cleanup_once(
            policy(cleanup_enabled=True),
            journal,
            lambda _: note(),
            lambda _: proof(row),
            remove,
            now=NOW,
        )
        assert result["uncertain"] == 1
    assert calls == ["note-1"]


@pytest.mark.parametrize(
    ("status", "body", "held"),
    [
        (401, b"", 0),
        (403, b"Forbidden", 0),
        (403, b'{"error":"target verification not permitted"}', 0),
        (404, b'{"error":"capture not found"}', 1),
        (404, b'{"error":"route not found"}', 0),
        (404, b"<html>missing</html>", 0),
        (500, b"", 0),
    ],
)
def test_unavailable_receipts_never_read_sources_and_only_unbound_ones_are_held(
    tmp_path, status, body, held
):
    from urllib.error import HTTPError

    with main.Journal(tmp_path) as journal:
        accepted(journal)

        def unavailable(_):
            raise HTTPError("https://capture.invalid", status, "Unavailable", {}, io.BytesIO(body))

        result = main.cleanup_once(
            policy(cleanup_enabled=True),
            journal,
            lambda _: pytest.fail("Unverified source was read"),
            unavailable,
            lambda _: pytest.fail("Unverified source was deleted"),
            now=NOW,
        )
    assert result["deleted"] == 0
    assert result["held"] == held
    assert result["failed"] == 1 - held


def test_old_revision_receipt_cannot_delete_new_current_revision(tmp_path):
    with main.Journal(tmp_path) as journal:
        old = accepted(journal)
        accepted(journal, note(plaintext="New revision"))
        result = main.cleanup_once(
            policy(cleanup_enabled=True),
            journal,
            lambda _: pytest.fail("new revision not filed"),
            lambda _: proof(old),
            lambda _: pytest.fail("old delete"),
            now=NOW,
        )
        assert result["deleted"] == 0


def test_native_delete_checks_exact_snapshot_exclusions_and_propagates_uncertainty():
    script = Path(__file__).parents[1] / "src/notes_intake/notes.jxa"
    harness = r"""
    const vm = require('node:vm'), fs = require('node:fs');
    let text='Original', reads=0, deletes=0, uncertain=false, present=true, noOp=false;
    const old=new Date('2020-01-01');
    const n={id:()=> 'note-1', name:()=> 'Title', plaintext:()=>{reads++;return text},
      body:()=> '<div>Original</div>', modificationDate:()=>old, creationDate:()=>old,
      passwordProtected:()=>false, shared:()=>false, attachments:{id:()=>[]}};
    const notes=()=>present?[n]:[]; notes.id=()=>present?['note-1']:[];
    const stable={...n};
    const allNotes={byId:id=>{if(id!=='note-1')throw Error('wrong ID');return stable}};
    const folder={id:()=> 'inbox-1',shared:()=>false,notes};
    const context={Date,Application:()=>({folders:()=>[folder],notes:allNotes,delete:target=>{
      if(target!==stable) throw Error('Deletion must target the global note by ID');
      deletes++; if(!noOp) present=false; if(uncertain) throw Error('reply lost');
    }})};
    vm.createContext(context); vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),context);
    const policy={inbox_id:'inbox-1',exclude_ids:[],quiet_seconds:900,note_id:'note-1'};
    const membership=JSON.parse(context.run(['presence',JSON.stringify({inbox_id:'inbox-1',note_id:'note-1'})]));
    if(reads || membership.present!==true || membership.note_id!=='note-1')
      throw Error('membership check read content or lost identity');
    policy.expected=JSON.parse(context.run(['read',JSON.stringify(policy)])).notes[0];
    text='Changed';
    const changed=JSON.parse(context.run(['delete',JSON.stringify(policy)]));
    if(deletes || changed.state!=='held') throw Error('changed source deleted');
    text='Original';policy.exclude_ids=['note-1'];const before=reads;
    const excluded=JSON.parse(context.run(['delete',JSON.stringify(policy)]));
    if(deletes || reads!==before || excluded.state!=='held') throw Error('exclusion bypassed');
    policy.exclude_ids=[];
    const good=JSON.parse(context.run(['delete',JSON.stringify(policy)]));
    if(deletes!==1 || good.state!=='deleted') throw Error('matching source not deleted');
    present=true;uncertain=true;let propagated=false;
    try {context.run(['delete',JSON.stringify(policy)])}catch(e){propagated=true}
    if(!propagated || deletes!==2) throw Error('uncertain deletion reported safe');
    present=true;uncertain=false;noOp=true;propagated=false;
    try {context.run(['delete',JSON.stringify(policy)])}catch(e){propagated=true}
    if(!propagated) throw Error('no-op deletion reported successful');
    console.log('guarded');
    """
    runtime = shutil.which("bun") or shutil.which("node")
    result = subprocess.run(
        [runtime, "-e", harness, str(script)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "guarded"


@pytest.mark.parametrize("present", [False, True])
def test_native_deletion_requires_independent_id_only_confirmation(monkeypatch, present):
    calls = []

    def run(command, **kwargs):
        calls.append((command[-2], json.loads(command[-1])))
        value = (
            {"state": "deleted", "note_id": "note-1"}
            if len(calls) == 1
            else {"note_id": "note-1", "present": present}
        )
        return subprocess.CompletedProcess(command, 0, json.dumps(value))

    monkeypatch.setattr(main.subprocess, "run", run)
    request = {"inbox_id": "inbox-1", "note_id": "note-1", "expected": note()}
    if present:
        with pytest.raises(ValueError, match="independent"):
            main.native("delete", request)
    else:
        assert main.native("delete", request)["state"] == "deleted"
    assert calls[1] == ("presence", {"inbox_id": "inbox-1", "note_id": "note-1"})


@pytest.mark.parametrize("present", [False, True])
def test_deleted_journal_can_only_be_reconciled_retained_with_current_presence(
    tmp_path, monkeypatch, present
):
    main.save_config(tmp_path / "config.json", policy())
    with main.Journal(tmp_path) as journal:
        row = accepted(journal)
        journal.db.execute(
            "INSERT INTO cleanup VALUES(?,?,?)",
            (row["capture_id"], "deleted", json.dumps(proof(row))),
        )
        journal.db.commit()
    calls = []

    def native(action, config):
        calls.append((action, config))
        return {"note_id": row["note_id"], "present": present}

    monkeypatch.setattr(main, "native", native)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "notes-intake",
            "--state-dir",
            str(tmp_path),
            "cleanup-reconcile",
            row["capture_id"],
            "--outcome",
            "retained",
            "--actor",
            "operator",
            "--reason",
            "Independent ID check contradicts deletion receipt",
        ],
    )
    if present:
        assert main.cli() == 0
    else:
        with pytest.raises(ValueError, match="present"):
            main.cli()
    assert calls == [("presence", {"inbox_id": policy()["inbox_id"], "note_id": row["note_id"]})]
    with main.Journal(tmp_path) as journal:
        assert journal.db.execute("SELECT state FROM cleanup").fetchone()[0] == (
            "retained" if present else "deleted"
        )


def test_installed_finalize_cli_uses_separate_operator_credential(tmp_path, monkeypatch):
    main.save_config(
        tmp_path / "config.json",
        {"enabled": False, "operator_url": "https://capture.example.invalid"},
    )
    monkeypatch.setenv("NOTES_FILING_TOKEN", "operator-token")
    monkeypatch.setenv("NOTES_INTAKE_TOKEN", "capture-token")
    capture_id = "45601840-1df2-47e5-9eb3-9175ed2932e3"
    seen = []

    def post(url, token, payload):
        assert url == "https://capture.example.invalid"
        assert token == "operator-token"
        assert payload == {
            "action": "finalize",
            "request": {
                "capture_id": capture_id,
                "actor": "fixture-session",
                "items": [{"table": "tasks", "id": "target"}],
            },
        }
        seen.append(payload)
        return {"state": "filed", "capture_id": capture_id}

    monkeypatch.setattr(main, "upload", post)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "notes-intake",
            "--state-dir",
            str(tmp_path),
            "finalize",
            capture_id,
            "--actor",
            "fixture-session",
            "--item",
            "tasks/target",
        ],
    )
    assert main.cli() == 0
    assert len(seen) == 1


def test_uncertain_state_requires_explicit_cli_reconciliation(tmp_path, monkeypatch):
    with main.Journal(tmp_path) as journal:
        row = accepted(journal)
        with journal.db:
            journal.db.execute(
                "INSERT INTO cleanup VALUES(?,?,?)",
                (row["capture_id"], "uncertain", json.dumps(proof(row))),
            )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "notes-intake",
            "--state-dir",
            str(tmp_path),
            "cleanup-reconcile",
            row["capture_id"],
            "--outcome",
            "retained",
            "--actor",
            "operator",
            "--reason",
            "Verified source still present",
        ],
    )
    assert main.cli() == 0
    with main.Journal(tmp_path) as journal:
        state, saved = journal.db.execute("SELECT state,proof FROM cleanup").fetchone()
        assert state == "retained"
        assert json.loads(saved)["reconciliation"]["reason"] == "Verified source still present"


def test_scheduled_pass_reports_cleanup_transport_failure_without_deleting(tmp_path, monkeypatch):
    main.save_config(
        tmp_path / "config.json",
        policy(cleanup_enabled=True, capture_url="https://capture.example.invalid"),
    )
    with main.Journal(tmp_path) as journal:
        accepted(journal)

    def native(action, config):
        assert action == "read"
        return {"notes": [note()], "held": 0}

    def unavailable(*args):
        raise ConnectionError("receipt service unavailable")

    monkeypatch.setattr(main, "native", native)
    monkeypatch.setattr(main, "token", lambda: "capture-token")
    monkeypatch.setattr(main, "upload", unavailable)
    monkeypatch.setattr(sys, "argv", ["notes-intake", "--state-dir", str(tmp_path), "once"])
    assert main.cli() == 1
    with main.Journal(tmp_path) as journal:
        assert journal.rows()[0]["status"] == "accepted"


def test_same_scheduled_pass_captures_and_cleans_queued_source(monkeypatch, tmp_path, capsys):
    config = policy(cleanup_enabled=True)
    config["capture_url"] = "https://capture.invalid/v1/intake/inbox"
    main.save_config(tmp_path / "config.json", config)
    monkeypatch.setattr("sys.argv", ["notes-intake", "--state-dir", str(tmp_path), "once"])
    monkeypatch.setattr(main, "token", lambda: "fixture-device")
    monkeypatch.setattr(main, "eligible", lambda *_: True)
    actions = []
    receipts = {}

    def exchange(url, credential, payload):
        assert url == config["capture_url"]
        assert credential == "fixture-device"
        capture = payload["capture_id"]
        action = payload.get("action", "submit")
        actions.append(action)
        if action == "submit":
            receipts[capture] = proof({"capture_id": capture, "payload": json.dumps(payload)})
            return {"status": "accepted", "capture_id": capture}
        assert action == "cleanup_receipt"
        return receipts[capture]

    def native(action, config):
        if action == "read":
            return {"notes": [note()], "held": 0}
        assert action == "delete"
        actions.append(action)
        return {"state": "deleted", "note_id": note()["id"]}

    monkeypatch.setattr(main, "upload", exchange)
    monkeypatch.setattr(main, "native", native)
    assert main.cli() == 0
    result = json.loads(capsys.readouterr().out)
    assert actions == ["submit", "cleanup_receipt", "delete"]
    assert result["accepted"] == result["cleanup"]["deleted"] == 1
