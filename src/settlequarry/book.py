import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime

from .domain import (
    AMOUNTS,
    MAX_BOOK,
    RULE,
    ZERO,
    BookError,
    Record,
    Statement,
    decode,
    key,
    packed,
    reconcile,
    sha,
    totals,
)

SCHEMA = """
CREATE TABLE user (
 name TEXT PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('analyst','checker','auditor')),
 token TEXT NOT NULL UNIQUE
) STRICT;
CREATE TABLE statement (ref TEXT PRIMARY KEY, source TEXT NOT NULL, rows INTEGER NOT NULL) STRICT;
CREATE TABLE record (
 ref TEXT PRIMARY KEY, statement TEXT NOT NULL REFERENCES statement(ref),
 line INTEGER NOT NULL, body TEXT NOT NULL
) STRICT;
CREATE TABLE snapshot (id INTEGER PRIMARY KEY CHECK(id=1), ref TEXT NOT NULL, rule TEXT NOT NULL) STRICT;
CREATE TABLE evidence (
 ref TEXT PRIMARY KEY, date TEXT NOT NULL, currency TEXT NOT NULL, status TEXT NOT NULL, body TEXT NOT NULL
) STRICT;
CREATE TABLE investigation (
 ref TEXT PRIMARY KEY REFERENCES evidence(ref), analyst TEXT REFERENCES user(name)
) STRICT;
CREATE TABLE proposal (
 ref TEXT PRIMARY KEY, investigation TEXT NOT NULL REFERENCES investigation(ref),
 kind TEXT NOT NULL CHECK(kind IN ('adjustment','reversal','match','acknowledge')),
 author TEXT NOT NULL REFERENCES user(name), detail TEXT NOT NULL,
 payload TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('PENDING','APPROVED','REJECTED'))
) STRICT;
CREATE INDEX proposal_case ON proposal(investigation);
CREATE UNIQUE INDEX proposal_pending ON proposal(investigation) WHERE state='PENDING';
CREATE TABLE posting (
 ref TEXT PRIMARY KEY REFERENCES proposal(ref), investigation TEXT NOT NULL REFERENCES investigation(ref),
 currency TEXT NOT NULL, minor INTEGER NOT NULL, reverses TEXT UNIQUE REFERENCES posting(ref)
) STRICT;
CREATE INDEX posting_case ON posting(investigation);
CREATE INDEX posting_currency ON posting(currency);
CREATE TABLE journal (
 seq INTEGER PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL, actor TEXT NOT NULL, ref TEXT NOT NULL,
 payload TEXT NOT NULL, previous TEXT NOT NULL, digest TEXT NOT NULL UNIQUE
) STRICT;
CREATE INDEX timeline_ref ON journal(ref,seq);
CREATE TRIGGER journal_update BEFORE UPDATE ON journal
BEGIN SELECT RAISE(ABORT, 'immutable audit events'); END;
CREATE TRIGGER journal_delete BEFORE DELETE ON journal
BEGIN SELECT RAISE(ABORT, 'immutable audit events'); END;
CREATE TRIGGER posting_update BEFORE UPDATE ON posting
BEGIN SELECT RAISE(ABORT, 'immutable balancing entries'); END;
CREATE TRIGGER posting_delete BEFORE DELETE ON posting
BEGIN SELECT RAISE(ABORT, 'immutable balancing entries'); END;
PRAGMA user_version=1;
"""
USER = re.compile(r"[a-z][a-z0-9_-]{0,39}")


class Book:
    def __init__(self, path):
        self.path = path.resolve()

    def init(self):
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(self.path)) as cx:
            cx.execute("PRAGMA journal_mode=WAL")
            cx.executescript(SCHEMA)

    @contextmanager
    def connect(self, write=False):
        if not self.path.is_file() or self.path.stat().st_mode & 0o077:
            raise BookError("initialize a private workbook with mode 0600")
        with (
            closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=4)) as cx,
            cx,
        ):
            cx.row_factory = sqlite3.Row
            cx.execute("PRAGMA foreign_keys=ON")
            cx.execute("PRAGMA synchronous=FULL")
            if cx.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise BookError("unknown investigation database version")
            cx.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield cx

    def add_user(self, name, role):
        if not USER.fullmatch(name) or role not in ("analyst", "checker", "auditor"):
            raise BookError("choose a valid user and role")
        token = secrets.token_urlsafe(32)
        with self.connect(write=True) as cx:
            if cx.execute("SELECT 1 FROM user WHERE name=?", (name,)).fetchone():
                raise BookError("user already exists")
            cx.execute("INSERT INTO user VALUES (?,?,?)", (name, role, sha(token)))
            append(cx, "user-created", "workbook-admin", name, {"name": name, "role": role})
        return token

    def identity(self, name):
        with self.connect() as cx:
            info = cx.execute("SELECT name,role FROM user WHERE name=?", (name,)).fetchone()
        return tuple(info) if info else None

    def auth(self, name, token):
        if not 32 <= len(token) <= 100:
            raise BookError("invalid access token")
        with self.connect() as cx:
            row = cx.execute("SELECT * FROM user WHERE name=?", (name,)).fetchone()
        if row is None or not hmac.compare_digest(row["token"], sha(token)):
            raise BookError("invalid access token")
        return row["name"], row["role"]

    def users(self):
        with self.connect() as cx:
            return [
                row[0]
                for row in cx.execute("SELECT name FROM user WHERE role='analyst' ORDER BY name")
            ]

    def ingest(self, actor, original: bytes):
        require(actor, "analyst")
        doc = Statement.model_validate(decode(original))
        ref = hashlib.sha256(original).hexdigest()
        result = {"statement": ref, "added": 0, "duplicate": 0}
        with self.connect(write=True) as cx:
            if cx.execute("SELECT 1 FROM statement WHERE ref=?", (ref,)).fetchone():
                return result | {"duplicate": len(doc.rows)}
            if cx.execute("SELECT 1 FROM snapshot WHERE id=1").fetchone():
                raise BookError(
                    "this scope is frozen; create a separate workbook to add source evidence"
                )
            count = cx.execute("SELECT count(*) FROM record").fetchone()[0]
            cx.execute("INSERT INTO statement VALUES (?,?,?)", (ref, doc.source, len(doc.rows)))
            for line, item in enumerate(doc.rows, 1):
                ref_key = key(item)
                body = packed(item.model_dump(mode="json"))
                old = cx.execute("SELECT body FROM record WHERE ref=?", (ref_key,)).fetchone()
                if old is not None:
                    if old["body"] != body:
                        raise BookError(f"record {ref_key} conflicts with its existing evidence")
                    result["duplicate"] += 1
                    continue
                if count + result["added"] >= MAX_BOOK:
                    raise BookError("workbook record limit reached")
                cx.execute("INSERT INTO record VALUES (?,?,?,?)", (ref_key, ref, line, body))
                result["added"] += 1
            append(cx, "statement-ingested", actor[0], ref, result | {"source": doc.source})
        return result

    def freeze(self, actor):
        require(actor, "analyst")
        with self.connect(write=True) as cx:
            ready = cx.execute("SELECT * FROM snapshot").fetchone()
            if ready:
                return ready["ref"]
            raw = [
                dict(row)
                for row in cx.execute("SELECT ref,statement,line,body FROM record ORDER BY ref")
            ]
            if not raw:
                raise BookError("import synthetic statements before reconciling")
            records = [Record.model_validate_json(row["body"]) for row in raw]
            groups = reconcile(records)
            verify_partition(records, groups)
            ref = sha([RULE, raw, groups])
            cx.execute("INSERT INTO snapshot VALUES (1,?,?)", (ref, RULE))
            for group in groups:
                cx.execute(
                    "INSERT INTO evidence VALUES (?,?,?,?,?)",
                    (
                        group["id"],
                        group["first_date"],
                        group["currency"],
                        group["result"],
                        packed(group),
                    ),
                )
                if group["result"] == "EXCEPTION":
                    cx.execute("INSERT INTO investigation(ref) VALUES (?)", (group["id"],))
                    append(
                        cx,
                        "case-opened",
                        actor[0],
                        group["id"],
                        {
                            "members": group["members"],
                            "difference": group["difference"],
                            "reasons": group["reasons"],
                            "snapshot": ref,
                            "currency": group["currency"],
                        },
                    )
            append(
                cx,
                "scope-frozen",
                actor[0],
                ref,
                {"records": len(records), "groups": len(groups), "rule": RULE},
            )
        return ref

    def statements(self):
        with self.connect() as cx:
            rows = [dict(row) for row in cx.execute("SELECT * FROM statement ORDER BY rowid")]
            head = cx.execute("SELECT ref FROM snapshot WHERE id=1").fetchone()
        return rows, head["ref"] if head else None

    def desk(self):
        with self.connect() as cx:
            groups = []
            for row in cx.execute(
                "SELECT e.body,i.analyst FROM evidence e LEFT JOIN investigation i "
                "ON e.ref=i.ref ORDER BY e.date,e.ref LIMIT 16000"
            ):
                item = json.loads(row["body"])
                if item["result"] == "EXCEPTION":
                    item |= case_state(cx, item, row["analyst"])
                groups.append(item)
            ready = cx.execute("SELECT ref FROM snapshot").fetchone()
        return {"scope": ready["ref"] if ready else None, "groups": groups}

    def matched(self, ref):
        with self.connect() as cx:
            row = cx.execute(
                "SELECT body FROM evidence WHERE ref=? AND status='MATCHED'", (ref,)
            ).fetchone()
            if not row:
                raise BookError("matched evidence group does not exist")
            doc = json.loads(row["body"])
            return doc | {"records": records_for(cx, doc)}

    def case(self, ref):
        with self.connect() as cx:
            evidence, analyst = get_case(cx, ref)
            members = records_for(cx, evidence)
            history = [
                event(row)
                for row in cx.execute("SELECT * FROM journal WHERE ref=? ORDER BY seq", (ref,))
            ]
            requests = [
                dict(row) | {"payload": json.loads(row["payload"])}
                for row in cx.execute(
                    "SELECT * FROM proposal WHERE investigation=? ORDER BY rowid", (ref,)
                )
            ]
            postings = [
                dict(row)
                for row in cx.execute(
                    "SELECT * FROM posting WHERE investigation=? ORDER BY rowid", (ref,)
                )
            ]
            state = case_state(cx, evidence, analyst)
        return (
            evidence
            | state
            | {"records": members, "timeline": history, "proposals": requests, "postings": postings}
        )

    def assign(self, actor, ref, analyst):
        require(actor, "analyst")
        with self.connect(write=True) as cx:
            _doc, assigned = get_case(cx, ref)
            if assigned and assigned != actor[0]:
                raise BookError("only the current analyst can reassign this case")
            candidate = cx.execute(
                "SELECT 1 FROM user WHERE name=? AND role='analyst'", (analyst,)
            ).fetchone()
            if candidate is None:
                raise BookError("select a provisioned analyst")
            if analyst != assigned:
                cx.execute("UPDATE investigation SET analyst=? WHERE ref=?", (analyst, ref))
                append(cx, "assigned", actor[0], ref, {"from": assigned, "to": analyst})

    def note(self, actor, ref, detail, evidence_ref=""):
        require(actor, "analyst")
        with self.connect(write=True) as cx:
            doc = owned(cx, actor, ref)
            if evidence_ref and evidence_ref not in doc["members"]:
                raise BookError("select an evidence row from this case")
            append(
                cx,
                "evidence-note",
                actor[0],
                ref,
                {"detail": reason(detail), "row": evidence_ref or None},
            )

    def propose(self, actor, ref, kind, details, rationale):
        require(actor, "analyst")
        why = reason(rationale)
        with self.connect(write=True) as cx:
            doc = owned(cx, actor, ref)
            if cx.execute(
                "SELECT 1 FROM proposal WHERE investigation=? AND state='PENDING'", (ref,)
            ).fetchone():
                raise BookError("this case already has a decision pending")
            payload = check_proposal(cx, doc, kind, details)
            request = secrets.token_hex(14)
            cx.execute(
                "INSERT INTO proposal VALUES (?,?,?,?,?,?,'PENDING')",
                (request, ref, kind, actor[0], why, packed(payload)),
            )
            append(
                cx,
                "proposed",
                actor[0],
                ref,
                {"proposal": request, "kind": kind, "payload": payload, "reason": why},
            )
        return request

    def decide(self, actor, ref, request, decision, rationale):
        require(actor, "checker")
        why = reason(rationale)
        if decision not in ("approve", "reject"):
            raise BookError("choose approve or reject")
        with self.connect(write=True) as cx:
            doc, _owner = get_case(cx, ref)
            proposal = cx.execute(
                "SELECT * FROM proposal WHERE ref=? AND investigation=?", (request, ref)
            ).fetchone()
            if not proposal or proposal["state"] != "PENDING" or proposal["author"] == actor[0]:
                raise BookError("only an independent checker can decide a pending proposal")
            kind = proposal["kind"]
            data = json.loads(proposal["payload"])
            if decision == "approve":
                data = check_proposal(cx, doc, kind, data)
                if kind in ("adjustment", "reversal"):
                    cx.execute(
                        "INSERT INTO posting VALUES (?,?,?,?,?)",
                        (request, ref, doc["currency"], data["minor"], data.get("reverses")),
                    )
            new = "APPROVED" if decision == "approve" else "REJECTED"
            cx.execute("UPDATE proposal SET state=? WHERE ref=?", (new, request))
            append(
                cx,
                decision,
                actor[0],
                ref,
                {"proposal": request, "kind": kind, "payload": data, "reason": why},
            )

    def audit(self):
        with self.connect() as cx:
            rows = [event(row) for row in cx.execute("SELECT * FROM journal ORDER BY seq")]
        return {"version": 1, "head": rows[-1]["digest"] if rows else ZERO, "events": rows}

    def report(self):
        with self.connect() as cx:
            snapshot = cx.execute("SELECT * FROM snapshot").fetchone()
            if not snapshot:
                raise BookError("reconcile before preparing a report")
            raw = [
                dict(row)
                for row in cx.execute("SELECT ref,statement,line,body FROM record ORDER BY ref")
            ]
            records = [Record.model_validate_json(row["body"]) for row in raw]
            groups = [
                json.loads(row["body"])
                for row in cx.execute("SELECT body FROM evidence ORDER BY rowid")
            ]
            if sha([snapshot["rule"], raw, groups]) != snapshot["ref"]:
                raise BookError(
                    "source rows or the evidence partition differ from the frozen scope"
                )
            verify_partition(records, groups)
            lines = {}
            for currency in sorted({record.currency for record in records}):
                expected = totals(
                    [r for r in records if r.currency == currency and r.kind == "payment"]
                )
                observed = totals(
                    [r for r in records if r.currency == currency and r.kind == "settlement"]
                )
                difference = {name: observed[name] - expected[name] for name in AMOUNTS}
                related = [group for group in groups if currency == group["currency"]]
                case_list = [group for group in related if group["result"] == "EXCEPTION"]
                posting = cx.execute(
                    "SELECT coalesce(sum(minor),0) FROM posting WHERE currency=?", (currency,)
                ).fetchone()[0]
                open_cases = sum(
                    case_state(cx, view, None)["state"] != "RESOLVED" for view in case_list
                )
                lines[currency] = {
                    "expected": expected,
                    "observed": observed,
                    "difference": difference,
                    "balanced_entries": posting,
                    "unresolved_net": difference["net"] + posting,
                    "open_cases": open_cases,
                    "matched_groups": len(related) - len(case_list),
                }
            head = cx.execute("SELECT digest FROM journal ORDER BY seq DESC LIMIT 1").fetchone()
        return {
            "rule": snapshot["rule"],
            "scope": snapshot["ref"],
            "currency": lines,
            "group_count": len(groups),
            "record_count": len(records),
            "audit_head": head["digest"],
            "verified_partition": True,
        }


def require(actor, role):
    if not actor or actor[1] != role:
        raise BookError(f"{role} role required")


def reason(text):
    text = text.strip()
    if not 8 <= len(text) <= 1500:
        raise BookError("provide a reason of 8 to 1500 characters")
    return text


def records_for(cx, evidence):
    members = []
    for identity in evidence["members"]:
        entry = dict(
            cx.execute(
                "SELECT r.*,s.source FROM record r JOIN statement s "
                "ON r.statement=s.ref WHERE r.ref=?",
                (identity,),
            ).fetchone()
        )
        entry["body"] = json.loads(entry["body"])
        members.append(entry)
    return members


def get_case(cx, ref):
    row = cx.execute(
        "SELECT e.body,i.analyst FROM investigation i JOIN evidence e ON e.ref=i.ref WHERE i.ref=?",
        (ref,),
    ).fetchone()
    if not row:
        raise BookError("case does not exist")
    return json.loads(row["body"]), row["analyst"]


def owned(cx, actor, ref):
    doc, analyst = get_case(cx, ref)
    if actor[0] != analyst:
        raise BookError("assign the case to the acting analyst before editing")
    return doc


def residual(cx, doc):
    net = cx.execute(
        "SELECT coalesce(sum(minor),0) FROM posting WHERE investigation=?", (doc["id"],)
    ).fetchone()[0]
    return doc["difference"]["net"] + net


def case_state(cx, doc, analyst):
    due = residual(cx, doc)
    options = cx.execute(
        "SELECT kind,state FROM proposal WHERE investigation=?", (doc["id"],)
    ).fetchall()
    approved = [row["kind"] for row in options if row["state"] == "APPROVED"]
    resolved = due == 0 and bool(set(approved) & {"adjustment", "match", "acknowledge"})
    status = (
        "PENDING"
        if any(row["state"] == "PENDING" for row in options)
        else "RESOLVED"
        if resolved
        else "OPEN"
    )
    return {"state": status, "analyst": analyst, "residual": due}


def check_proposal(cx, doc, kind, details):
    current = residual(cx, doc)
    why = set(doc["reasons"])
    acknowledged = cx.execute(
        "SELECT 1 FROM proposal WHERE investigation=? AND state='APPROVED' "
        "AND kind IN ('match','acknowledge')",
        (doc["id"],),
    ).fetchone()
    if kind == "adjustment":
        value = details.get("minor")
        if why & {"ambiguous", "candidate-analysis-limit", "currency-conflict"}:
            raise BookError(
                "resolve identity and currency ambiguity before considering an adjustment"
            )
        if (
            type(value) is not int
            or not -(10**12) <= value <= 10**12
            or value * current >= 0
            or abs(value) > abs(current)
        ):
            raise BookError(
                "adjustment must reduce the current signed variance without crossing zero"
            )
        return {"minor": value}
    if kind == "reversal":
        original = details.get("reverses")
        row = cx.execute(
            "SELECT * FROM posting WHERE ref=? AND investigation=? AND reverses IS NULL",
            (original, doc["id"]),
        ).fetchone()
        if not row or cx.execute("SELECT 1 FROM posting WHERE reverses=?", (original,)).fetchone():
            raise BookError("select an eligible unreversed entry from this case")
        return {"minor": -row["minor"], "reverses": original}
    if kind == "acknowledge":
        if current != 0 or "ambiguous" in why or "candidate-analysis-limit" in why or acknowledged:
            raise BookError("only a zero-variance non-ambiguous exception can be acknowledged")
        return {}
    if kind == "match":
        if "ambiguous" not in why or current != 0 or acknowledged:
            raise BookError("this case has no unresolved exact pairing review")
        selected = details.get("pairs")
        allowed = {
            (pair["payment"], pair["settlement"])
            for pair in doc["candidates"]
            if pair["exact_breakdown"]
        }
        if not isinstance(selected, list) or any(
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(isinstance(v, str) for v in pair)
            for pair in selected
        ):
            raise BookError("select eligible evidence pairs")
        flat = [identity for pair in selected for identity in pair]
        if (
            len(flat) != len(set(flat))
            or set(flat) != set(doc["members"])
            or any(tuple(pair) not in allowed for pair in selected)
        ):
            raise BookError("select a complete, non-overlapping pairing from the evidence")
        return {"pairs": sorted(selected)}
    raise BookError("unsupported proposal type")


def verify_partition(records, groups):
    index = {key(record): record for record in records}
    used = set()
    for view in groups:
        ids = view["members"]
        try:
            members = [index[ref] for ref in ids]
        except KeyError as exc:
            raise BookError("reconciliation evidence points to a missing row") from exc
        if (
            len(ids) != len(set(ids))
            or used.intersection(ids)
            or any(r.currency != view["currency"] for r in members)
        ):
            raise BookError("reconciliation group duplicates or crosses evidence")
        expected = totals([record for record in members if record.kind == "payment"])
        observed = totals([record for record in members if record.kind == "settlement"])
        if (
            expected != view["expected"]
            or observed != view["observed"]
            or {name: observed[name] - expected[name] for name in AMOUNTS} != view["difference"]
        ):
            raise BookError("reconciliation group does not tie to source amounts")
        used.update(ids)
    if set(index) != used:
        raise BookError("reconciliation leaves source rows unaccounted for")


def append(cx, action, actor, ref, data):
    old = cx.execute("SELECT seq,digest FROM journal ORDER BY seq DESC LIMIT 1").fetchone()
    number, tail = (old["seq"] + 1, old["digest"]) if old else (1, ZERO)
    stamp = datetime.now(UTC).isoformat(timespec="microseconds")
    body = {
        "seq": number,
        "at": stamp,
        "action": action,
        "actor": actor,
        "ref": ref,
        "payload": data,
        "previous": tail,
    }
    cx.execute(
        "INSERT INTO journal VALUES (?,?,?,?,?,?,?,?)",
        (number, stamp, action, actor, ref, packed(data), tail, sha(body)),
    )


def event(row):
    return dict(row) | {"payload": json.loads(row["payload"])}


def verify_audit(audit, head=None):
    try:
        anchor = ZERO
        if (
            not isinstance(audit, dict)
            or audit.keys() != {"version", "head", "events"}
            or type(audit["version"]) is not int
            or audit["version"] != 1
            or not isinstance(audit["events"], list)
        ):
            return False
        text_fields = ("at", "action", "actor", "ref", "previous", "digest")
        for number, entry in enumerate(audit["events"], 1):
            if (
                not isinstance(entry, dict)
                or entry.keys() != {"seq", "payload", *text_fields}
                or type(entry["seq"]) is not int
                or not isinstance(entry["payload"], dict)
                or not all(isinstance(entry[key], str) and entry[key] for key in text_fields)
            ):
                return False
            computed = sha({name: val for name, val in entry.items() if name != "digest"})
            if (
                entry["seq"] != number
                or entry["previous"] != anchor
                or not hmac.compare_digest(entry["digest"], computed)
            ):
                return False
            anchor = computed
        return hmac.compare_digest(audit["head"], anchor) and (
            head is None or hmac.compare_digest(head, anchor)
        )
    except (KeyError, ValueError, TypeError, AttributeError):
        return False
