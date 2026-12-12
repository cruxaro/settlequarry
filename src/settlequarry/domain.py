import hashlib
import json
from collections import defaultdict, deque
from datetime import date
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

CURRENCIES = {"USD": 2, "EUR": 2, "GBP": 2, "CAD": 2, "JPY": 0, "KWD": 3}
Currency = Literal["USD", "EUR", "GBP", "CAD", "JPY", "KWD"]
Identity = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,59}$")]
Minor = Annotated[int, Field(ge=-(10**12), le=10**12)]
MAX_BATCH = 5000
MAX_BOOK = 16000
MAX_IMPORT = 4 * 1024 * 1024
AMOUNTS = ("gross", "fee", "adjustment", "net")
RULE = "settlement-evidence-v1"
ZERO = "0" * 64


class BookError(ValueError):
    pass


def packed(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    )


def sha(value):
    return hashlib.sha256(packed(value).encode()).hexdigest()


def decode(raw, limit=MAX_IMPORT):
    if len(raw) > limit:
        raise BookError("import exceeds the size limit")

    def obj(pairs):
        output = {}
        for name, value in pairs:
            if name in output:
                raise BookError("duplicate JSON properties")
            output[name] = value
        return output

    def invalid(_):
        raise BookError("floating point values are unsupported")

    try:
        return json.loads(raw, object_pairs_hook=obj, parse_constant=invalid, parse_float=invalid)
    except (ValueError, RecursionError, UnicodeError) as exc:
        raise BookError("invalid JSON or non-integer amount") from exc


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Record(Strict):
    id: Identity
    kind: Literal["payment", "settlement"]
    stream: Identity
    currency: Currency
    date: str
    reference: Identity | None = None
    batch: Identity | None = None
    gross: Minor
    fee: Minor
    adjustment: Minor
    net: Minor

    @field_validator("date")
    @classmethod
    def simple_date(cls, value):
        try:
            day = date.fromisoformat(value)
        except (ValueError, TypeError) as exc:
            raise ValueError("use ISO YYYY-MM-DD") from exc
        if day.isoformat() != value:
            raise ValueError("use canonical ISO YYYY-MM-DD")
        return value

    @model_validator(mode="after")
    def money(self):
        if self.net != self.gross - self.fee + self.adjustment:
            raise ValueError("net must equal gross minus fee plus adjustment, in minor units")
        return self


class Statement(Strict):
    dataset: Literal["synthetic"]
    source: Identity
    rows: list[Record] = Field(min_length=1, max_length=MAX_BATCH)


def amount(currency, minor):
    scale = CURRENCIES[currency]
    if scale == 0:
        return f"{currency} {minor:,}"
    sign = "-" if minor < 0 else ""
    whole, fractional = divmod(abs(minor), 10**scale)
    return f"{currency} {sign}{whole:,}.{fractional:0{scale}d}"


def key(record):
    return f"{record.kind}/{record.id}"


def value(record):
    return tuple(getattr(record, name) for name in AMOUNTS)


def totals(records):
    return {name: sum(getattr(record, name) for record in records) for name in AMOUNTS}


def separate(rows):
    return (
        [row for row in rows if row.kind == "payment"],
        [row for row in rows if row.kind == "settlement"],
    )


def age(payment, settlement):
    return (date.fromisoformat(settlement.date) - date.fromisoformat(payment.date)).days


def candidates(payments, settled, max_age):
    pairs = []
    for pay in sorted(payments, key=key):
        for settle in sorted(settled, key=key):
            if 0 <= age(pay, settle) <= max_age:
                pairs.append(
                    {
                        "payment": key(pay),
                        "settlement": key(settle),
                        "days": age(pay, settle),
                        "exact_breakdown": value(pay) == value(settle),
                    }
                )
    return pairs


def group(method, rows, options=None, currency_conflict=False):
    ordered = sorted(rows, key=lambda row: (row.date, row.kind, row.id))
    payments, settled = separate(ordered)
    expected, observed = totals(payments), totals(settled)
    diffs = {name: observed[name] - expected[name] for name in AMOUNTS}
    reasons = []
    if not payments:
        reasons.append("orphan-settlement")
    if not settled:
        reasons.append("unsettled-payment")
    if currency_conflict:
        reasons.append("currency-conflict")
    if payments and settled:
        if method == "oversized":
            reasons.append("candidate-analysis-limit")
        elif method != "batch" and (len(payments) != 1 or len(settled) != 1):
            reasons.append("ambiguous")
        elif age(payments[0], settled[0]) < 0 or age(payments[0], settled[-1]) > (
            3 if method == "amount-date" else 14
        ):
            reasons.append("settlement-window")
        reasons.extend(f"{field}-variance" for field in AMOUNTS if diffs[field])
    ids = [key(row) for row in ordered]
    return {
        "id": sha([RULE, method, ids])[:28],
        "method": method,
        "members": ids,
        "currency": ordered[0].currency,
        "stream": ordered[0].stream,
        "first_date": ordered[0].date,
        "last_date": ordered[-1].date,
        "expected": expected,
        "observed": observed,
        "difference": diffs,
        "reasons": reasons,
        "candidates": options or [],
        "count_payment": len(payments),
        "count_settlement": len(settled),
        "result": "EXCEPTION" if reasons else "MATCHED",
    }


def unreferenced(rows):
    left, right = separate(rows)
    if len(left) * len(right) > 4096:
        return [group("oversized", rows)]
    all_pairs = candidates(left, right, 3)
    references = {key(row): row for row in rows}
    edges = defaultdict(set)
    for pair in all_pairs:
        a, b = pair["payment"], pair["settlement"]
        edges[a].add(b)
        edges[b].add(a)
    results, remaining = [], set(references)
    for first in sorted(references):
        if first not in remaining:
            continue
        queue = deque([first])
        component = {first}
        remaining.remove(first)
        while queue:
            row = queue.popleft()
            for neighbor in edges[row] & remaining:
                remaining.remove(neighbor)
                component.add(neighbor)
                queue.append(neighbor)
        options = [
            pair
            for pair in all_pairs
            if pair["payment"] in component and pair["settlement"] in component
        ]
        if len(options) > 100 or len(component) > 24:
            results.append(group("oversized", [references[name] for name in component]))
        else:
            results.append(group("amount-date", [references[name] for name in component], options))
    return results


def reconcile(records):
    identities = set()
    explicit = defaultdict(list)
    same_key = defaultdict(set)
    missing_ref = defaultdict(list)
    for row in records:
        ident = key(row)
        if ident in identities:
            raise BookError("reconciliation cannot contain repeated evidence IDs")
        identities.add(ident)
        scope = (row.stream, row.currency)
        if row.batch or row.reference:
            rule, group_id = ("batch", row.batch) if row.batch else ("reference", row.reference)
            explicit[(*scope, rule, group_id)].append(row)
            same_key[(row.stream, rule, group_id)].add(row.currency)
        else:
            missing_ref[(*scope, row.net)].append(row)
    groups = []
    for (stream, _currency, method, ref), rows in explicit.items():
        left, right = separate(rows)
        conflict = (not left or not right) and len(same_key[(stream, method, ref)]) > 1
        if method == "reference" and len(left) * len(right) > 100:
            groups.append(group("oversized", rows, currency_conflict=conflict))
            continue
        pairs = candidates(left, right, 14) if method == "reference" else None
        groups.append(group(method, rows, pairs, currency_conflict=conflict))
    for rows in missing_ref.values():
        groups.extend(unreferenced(rows))
    return sorted(groups, key=lambda view: (view["currency"], view["first_date"], view["id"]))
