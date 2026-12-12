from .domain import packed

DAY = "2026-09-02"
PAID = "2026-09-01"


def record(kind, id_, gross, fee=0, adjustment=0, **settings):
    return {
        "id": id_,
        "kind": kind,
        "gross": gross,
        "fee": fee,
        "adjustment": adjustment,
        "net": gross - fee + adjustment,
        "currency": settings.pop("currency", "USD"),
        "stream": "simulated-web-store",
        "date": PAID if kind == "payment" else DAY,
        **settings,
    }


def sample():
    pay = [
        record("payment", "P-102", 10000, 300, reference="wire-102"),
        record("payment", "P-118", 6000, 100, batch="daily-a"),
        record("payment", "P-119", 4000, 70, batch="daily-a"),
        record("payment", "P-205", 12500, 250, reference="wire-205"),
        record("payment", "P-210", 1800, 10),
        record("payment", "P-211", 1800, 10),
        record("payment", "P-300", 2200, reference="wire-300", currency="JPY"),
        record("payment", "P-400", 999, reference="wire-currency", currency="EUR"),
        record("payment", "P-500", 2500, 25, adjustment=12, reference="wire-500", currency="KWD"),
    ]
    settlement = [
        record("settlement", "S-102", 10000, 300, reference="wire-102"),
        record("settlement", "S-118", 4500, 80, batch="daily-a"),
        record("settlement", "S-119", 5500, 90, batch="daily-a"),
        record("settlement", "S-205", 12500, 375, reference="wire-205"),
        record("settlement", "S-210", 1800, 10),
        record("settlement", "S-211", 1800, 10),
        record("settlement", "S-401", 999, reference="wire-currency", currency="GBP"),
        record(
            "settlement", "S-500", 2500, 25, adjustment=12, reference="wire-500", currency="KWD"
        ),
    ]
    return pay, settlement


def load_sample(book, actor):
    pay, settle = sample()
    for name, data in (("synthetic-payments", pay), ("synthetic-settlements", settle)):
        book.ingest(actor, packed({"dataset": "synthetic", "source": name, "rows": data}).encode())
    return book.freeze(actor)
