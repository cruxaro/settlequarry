"""Record source-ground-truth matching quality and time over bounded synthetic data."""

import json
import tempfile
import time
from collections import Counter
from pathlib import Path

from settlequarry.book import Book
from settlequarry.demo import record
from settlequarry.domain import packed


def fixture():
    payments, settlements = [], []
    expected = {}
    for n in range(1200):
        code = ("USD", "EUR", "JPY", "KWD")[n % 4]
        pay_id = f"PAY-{n}"
        settle_id = f"STL-{n}"
        key = f"REF-{n}"
        gross = 15_000 + n
        fee = 15
        anomaly = n % 10 == 0
        missing = n % 29 == 0 and not anomaly
        payments.append(record("payment", pay_id, gross, fee, reference=key, currency=code))
        if not missing:
            settlements.append(
                record(
                    "settlement",
                    settle_id,
                    gross,
                    fee + (3 if anomaly else 0),
                    reference=key,
                    currency=code,
                )
            )
        expected["payment/" + pay_id] = (
            "fee-variance" if anomaly else "unsettled-payment" if missing else "MATCHED"
        )
    return payments, settlements, expected


def main():
    payments, settlements, labels = fixture()
    with tempfile.TemporaryDirectory(prefix="settlequarry-measure-") as work:
        book = Book(Path(work) / "native.sqlite")
        book.init()
        account = ("analyst", "analyst")
        book.add_user(*account)
        start = time.perf_counter()
        for name, rows in (("payments", payments), ("settlements", settlements)):
            book.ingest(
                account, packed({"dataset": "synthetic", "source": name, "rows": rows}).encode()
            )
        ingestion = time.perf_counter() - start
        start = time.perf_counter()
        book.freeze(account)
        evaluation = time.perf_counter() - start
        actual = {}
        for group in book.desk()["groups"]:
            for row in group["members"]:
                if row.startswith("payment/"):
                    actual[row] = group["reasons"][0] if group["reasons"] else "MATCHED"
        confusion = Counter(
            (expected, actual.get(ref, "ABSENT")) for ref, expected in labels.items()
        )
        correct = sum(expected == actual.get(ref) for ref, expected in labels.items())
        assert correct == 1200
        report = book.report()
        print(
            json.dumps(
                {
                    "record_count": report["record_count"],
                    "groups": report["group_count"],
                    "labeled_payment_groups": len(labels),
                    "correct_groups": correct,
                    "ingestion_seconds": ingestion,
                    "reconciliation_seconds": evaluation,
                    "confusion": {
                        f"{expected}/{observed}": count
                        for (expected, observed), count in sorted(confusion.items())
                    },
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
