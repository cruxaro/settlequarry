import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from pydantic import ValidationError

from settlequarry.book import Book, verify_audit, verify_partition
from settlequarry.demo import load_sample, record, sample
from settlequarry.domain import AMOUNTS, BookError, Record, amount, packed, reconcile
from settlequarry.web import app_for

ANALYST = ("alex", "analyst")
OTHER = ("blair", "analyst")
CHECKER = ("casey", "checker")
AUDITOR = ("devon", "auditor")


@pytest.fixture
def workspace(tmp_path):
    book = Book(tmp_path / "work.sqlite")
    book.init()
    for name, role in (ANALYST, OTHER, CHECKER, AUDITOR):
        book.add_user(name, role)
    return book


def import_bytes(source, rows):
    return packed({"dataset": "synthetic", "source": source, "rows": rows}).encode()


def case_by(book, member):
    return next(g["id"] for g in book.desk()["groups"] if member in g["members"])


def test_exact_group_and_currency_totals(workspace):
    load_sample(workspace, ANALYST)
    report = workspace.report()
    assert report["record_count"] == 17 and report["group_count"] == 8
    assert report["verified_partition"]
    assert report["currency"]["USD"]["expected"]["net"] == 35360
    assert report["currency"]["USD"]["difference"] == {
        "gross": 0,
        "fee": 125,
        "adjustment": 0,
        "net": -125,
    }
    assert report["currency"]["JPY"]["unresolved_net"] == -2200
    assert report["currency"]["EUR"]["unresolved_net"] == -999
    assert report["currency"]["GBP"]["unresolved_net"] == 999
    batch = workspace.matched(case_by(workspace, "payment/P-118"))
    assert batch["method"] == "batch"
    assert batch["count_payment"] == batch["count_settlement"] == 2
    assert batch["expected"]["net"] == batch["observed"]["net"] == 9830
    assert workspace.matched(case_by(workspace, "payment/P-102"))["method"] == "reference"
    assert "currency-conflict" in workspace.case(case_by(workspace, "payment/P-400"))["reasons"]
    assert amount("KWD", -7) == "KWD -0.007" and amount("JPY", 12) == "JPY 12"


def test_reconciliation_independent_decimal_oracle():
    pays, settled = sample()
    rows = [Record.model_validate(row) for row in pays + settled]
    groups = reconcile(rows)
    assert reconcile(list(reversed(rows))) == groups
    verify_partition(rows, groups)
    # Independently sum the source statements in exact decimal major units.
    scales = {"USD": 100, "EUR": 100, "GBP": 100, "JPY": 1, "KWD": 1000}
    for code, scaled in scales.items():
        for field in AMOUNTS:
            expected = sum(Decimal(row[field]) / scaled for row in pays if row["currency"] == code)
            observed = sum(
                Decimal(row[field]) / scaled for row in settled if row["currency"] == code
            )
            assert sum(
                g["difference"][field] for g in groups if g["currency"] == code
            ) == scaled * (observed - expected)


def test_import_identity_freeze_and_integrity(workspace):
    raw = import_bytes("payments-lab", [record("payment", "P-1", 500, reference="r")])
    assert workspace.ingest(ANALYST, raw)["added"] == 1
    assert workspace.ingest(ANALYST, raw)["duplicate"] == 1
    with pytest.raises(BookError, match="conflicts"):
        workspace.ingest(
            ANALYST,
            import_bytes(
                "different-lab",
                [
                    record("payment", "P-2", 1400, reference="new"),
                    record("payment", "P-1", 600, reference="r"),
                ],
            ),
        )
    bad = record("settlement", "S-1", 500, reference="r") | {"net": 499}
    with pytest.raises(ValidationError, match="net must equal"):
        workspace.ingest(ANALYST, import_bytes("bad-statement", [bad]))
    ref = workspace.freeze(ANALYST)
    assert workspace.freeze(ANALYST) == ref
    assert workspace.report()["record_count"] == 1
    with pytest.raises(BookError, match="frozen"):
        workspace.ingest(
            ANALYST, import_bytes("late", [record("settlement", "S-1", 500, reference="r")])
        )
    with workspace.connect(write=True) as cx:
        cx.execute("UPDATE record SET line=9 WHERE ref='payment/P-1'")
    with pytest.raises(BookError, match="frozen scope"):
        workspace.report()


def test_owned_adjustment_and_reversal(workspace):
    load_sample(workspace, ANALYST)
    case = case_by(workspace, "payment/P-205")
    workspace.assign(ANALYST, case, OTHER[0])
    with pytest.raises(BookError, match="acting analyst"):
        workspace.note(ANALYST, case, "Analyst changed.", "payment/P-205")
    with pytest.raises(BookError, match="case"):
        workspace.note(OTHER, case, "Incorrect evidence.", "payment/P-102")
    workspace.note(OTHER, case, "Expected fee differs from settlement export.", "settlement/S-205")
    for quantity in (-125, 126, 0, 125.0):
        with pytest.raises(BookError, match="reduce"):
            workspace.propose(
                OTHER, case, "adjustment", {"minor": quantity}, "Correcting known variance."
            )
    proposal = workspace.propose(
        OTHER, case, "adjustment", {"minor": 125}, "Confirmed extra synthetic fee."
    )
    with pytest.raises(BookError, match="pending"):
        workspace.propose(OTHER, case, "adjustment", {"minor": 125}, "Another proposed change.")
    with pytest.raises(BookError, match="checker"):
        workspace.decide(OTHER, case, proposal, "approve", "Self-approval denied.")
    workspace.decide(CHECKER, case, proposal, "approve", "Verified statement variance.")
    assert workspace.report()["currency"]["USD"]["unresolved_net"] == 0
    assert workspace.case(case)["state"] == "RESOLVED"
    reverse = workspace.propose(
        OTHER, case, "reversal", {"reverses": proposal}, "New evidence invalidated fee assumption."
    )
    workspace.decide(CHECKER, case, reverse, "approve", "Approved reversible reassessment.")
    assert workspace.report()["currency"]["USD"]["unresolved_net"] == -125
    assert workspace.case(case)["state"] == "OPEN"
    assert [row["minor"] for row in workspace.case(case)["postings"]] == [125, -125]
    with pytest.raises(BookError, match="eligible"):
        workspace.propose(
            OTHER, case, "reversal", {"reverses": proposal}, "Already reversed evidence."
        )
    audit = workspace.audit()
    assert verify_audit(audit, audit["head"])
    assert not verify_audit(audit, "a" * 64)
    audit["events"][-1]["payload"]["reason"] = "Modified after the fact."
    assert not verify_audit(audit)


def test_ambiguous_requires_complete_review(workspace):
    load_sample(workspace, ANALYST)
    ref = case_by(workspace, "payment/P-210")
    assert len(workspace.case(ref)["candidates"]) == 4
    assert workspace.case(ref)["state"] == "OPEN"
    workspace.assign(ANALYST, ref, ANALYST[0])
    a, b = ["payment/P-210", "settlement/S-210"], ["payment/P-211", "settlement/S-211"]
    bad = [a]
    with pytest.raises(BookError, match="complete"):
        workspace.propose(ANALYST, ref, "match", {"pairs": bad}, "Review only one pair.")
    request = workspace.propose(
        ANALYST, ref, "match", {"pairs": [a, b]}, "Accompanying report resolves the pairing."
    )
    workspace.decide(
        CHECKER, ref, request, "reject", "The accompanying report needs a second check."
    )
    assert workspace.case(ref)["state"] == "OPEN"
    final = workspace.propose(
        ANALYST, ref, "match", {"pairs": [a, b]}, "Independently confirmed the paired references."
    )
    workspace.decide(CHECKER, ref, final, "approve", "Confirmed every row is consumed once.")
    assert workspace.case(ref)["state"] == "RESOLVED"
    assert workspace.case(ref)["postings"] == []


def test_process_exit_between_posting_and_audit_then_duplicate_race(workspace):
    load_sample(workspace, ANALYST)
    ref = case_by(workspace, "payment/P-205")
    workspace.assign(ANALYST, ref, ANALYST[0])
    request = workspace.propose(
        ANALYST, ref, "adjustment", {"minor": 125}, "Proposed balancing correction."
    )
    before = workspace.audit()["head"]
    inject = """
import sys, os
from pathlib import Path
from settlequarry import book
workspace=book.Book(Path(sys.argv[1]))
def stop(*args):
    os._exit(77)
book.append = stop
workspace.decide(('casey','checker'), sys.argv[2], sys.argv[3], 'approve', 'Approved in aborted process.')
"""
    task = subprocess.run(
        [sys.executable, "-c", inject, str(workspace.path), ref, request], check=False
    )
    assert task.returncode == 77
    assert workspace.audit()["head"] == before
    assert workspace.case(ref)["postings"] == [] and workspace.case(ref)["state"] == "PENDING"

    def decide(_):
        try:
            workspace.decide(CHECKER, ref, request, "approve", "Checked rollback and approval.")
            return True
        except BookError:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert list(executor.map(decide, range(2))).count(True) == 1
    assert len(workspace.case(ref)["postings"]) == 1
    with (
        pytest.raises(sqlite3.IntegrityError, match="immutable"),
        workspace.connect(write=True) as cx,
    ):
        cx.execute("DELETE FROM posting")


def test_web_sessions_roles_and_csrf(workspace):
    token = workspace.add_user("viewer", "auditor")
    client = app_for(workspace, os.urandom(32)).test_client()
    host = {"base_url": "http://127.0.0.1"}
    assert client.post("/login", data={"name": "viewer", "token": token}, **host).status_code == 403
    assert client.get("/", base_url="http://invalid.example").status_code == 400
    client.get("/login", **host)
    with client.session_transaction(**host) as session:
        csrf = session["csrf"]
    credentials = {"name": "viewer", "token": token, "csrf": csrf}
    assert client.post("/login", data=credentials, **host).status_code == 303
    assert client.get("/audit.json", **host).status_code == 200
    client.get("/", **host)
    with client.session_transaction(**host) as session:
        csrf = session["csrf"]
    assert client.post("/freeze", data={"csrf": csrf}, **host).status_code == 403


def test_verify_audit_rejects_wrong_journal_shapes(tmp_path):
    from settlequarry.domain import sha

    book = Book(tmp_path / "journal.sqlite")
    book.init()
    empty = book.audit()
    assert verify_audit(empty)
    for bad in ({"events": {}}, {"events": ""}, {"version": True}, {"extra": 1}):
        assert not verify_audit(empty | bad)

    book.add_user(*AUDITOR)
    audit = book.audit()
    assert verify_audit(audit, audit["head"])
    for change in ({"seq": True}, {"seq": 1.0}, {"actor": None}, {"payload": []}):
        entry = audit["events"][0] | change
        del entry["digest"]
        head = sha(entry)
        assert not verify_audit(audit | {"head": head, "events": [entry | {"digest": head}]})
