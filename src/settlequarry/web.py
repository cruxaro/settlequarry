import hmac
import secrets

from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from pydantic import ValidationError

from .demo import load_sample
from .domain import MAX_IMPORT, BookError, amount, packed


def app_for(book, secret):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secret,
        TRUSTED_HOSTS=["127.0.0.1"],
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        MAX_CONTENT_LENGTH=MAX_IMPORT + 65536,
        MAX_FORM_MEMORY_SIZE=65536,
    )
    app.jinja_env.filters["amount"] = amount

    @app.before_request
    def prepare():
        if request.routing_exception:
            raise request.routing_exception
        name = session.get("actor")
        g.actor = book.identity(name) if name else None
        if request.method == "POST":
            token = session.get("csrf")
            if not token or not hmac.compare_digest(
                token.encode(), request.form.get("csrf", "").encode()
            ):
                abort(403)
        if request.endpoint not in ("login", "static") and not g.actor:
            return redirect(url_for("login"))
        return None

    @app.context_processor
    def context():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        return {"csrf": session["csrf"]}

    @app.after_request
    def secure(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    @app.errorhandler(BookError)
    @app.errorhandler(ValidationError)
    def invalid(error):
        return render_template("message.html", error=str(error)[:1200]), 422

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            try:
                name, _ = book.auth(request.form["name"], request.form["token"])
            except BookError:
                return render_template("login.html", error=True), 401
            session.clear()
            session["actor"] = name
            return redirect(url_for("desk"), 303)
        return render_template("login.html", error=False)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"), 303)

    @app.get("/")
    def desk():
        state = request.args.get("state", "")
        currency = request.args.get("currency", "")
        queue = book.desk()
        cases = [case for case in queue["groups"] if case["result"] == "EXCEPTION"]
        found = [
            case
            for case in cases
            if (not state or state == case["state"])
            and (not currency or currency == case["currency"])
            and (not request.args.get("mine") or case["analyst"] == g.actor[0])
        ]
        page_arg = request.args.get("page", "1")
        page = (
            int(page_arg) if page_arg.isascii() and page_arg.isdigit() and len(page_arg) <= 5 else 1
        )
        page = max(1, page)
        totals = {
            status: sum(case["state"] == status for case in cases)
            for status in ("OPEN", "PENDING", "RESOLVED")
        }
        return render_template(
            "desk.html",
            rows=found[(page - 1) * 40 : page * 40],
            totals=totals,
            scope=queue["scope"],
            state=state,
            currency=currency,
            page=page,
            found=len(found),
            currencies=sorted({r["currency"] for r in cases}),
            mine=bool(request.args.get("mine")),
        )

    @app.route("/statements", methods=["GET", "POST"])
    def statements():
        if request.method == "POST":
            if g.actor[1] != "analyst":
                abort(403)
            if request.form.get("action") == "sample":
                load_sample(book, g.actor)
                return redirect(url_for("desk"), 303)
            upload = request.files.get("statement")
            if not upload:
                raise BookError("select a synthetic JSON statement")
            result = book.ingest(g.actor, upload.stream.read(MAX_IMPORT + 1))
            flash(
                f"Statement indexed. {result['added']} rows and {result['duplicate']} duplicates."
            )
            return redirect(url_for("statements"), 303)
        records, scope = book.statements()
        return render_template("statements.html", scope=scope, records=records)

    @app.post("/freeze")
    def freeze():
        if g.actor[1] != "analyst":
            abort(403)
        book.freeze(g.actor)
        return redirect(url_for("desk"), 303)

    @app.get("/cases/<ref>")
    def view(ref):
        return render_template("case.html", row=book.case(ref), analysts=book.users())

    @app.post("/cases/<ref>/<action>")
    def update(ref, action):
        if action == "decide":
            if g.actor[1] != "checker":
                abort(403)
            book.decide(
                g.actor,
                ref,
                request.form["proposal"],
                request.form["decision"],
                request.form["rationale"],
            )
        elif g.actor[1] != "analyst":
            abort(403)
        elif action == "assign":
            book.assign(g.actor, ref, request.form["analyst"])
        elif action == "note":
            book.note(g.actor, ref, request.form["detail"], request.form.get("evidence", ""))
        elif action == "propose":
            kind = request.form["kind"]
            payload = {}
            if kind == "adjustment":
                raw = request.form.get("minor", "")
                if (
                    not raw.strip().lstrip("-").isascii()
                    or not raw.strip().lstrip("-").isdigit()
                    or len(raw) > 15
                ):
                    raise BookError("enter the signed adjustment as an integer minor-unit amount")
                try:
                    payload["minor"] = int(raw)
                except ValueError as exc:
                    raise BookError("enter a single signed integer") from exc
            elif kind == "reversal":
                payload["reverses"] = request.form["reverses"]
            elif kind == "match":
                payload["pairs"] = [row.split(":") for row in request.form.getlist("pair")]
            book.propose(g.actor, ref, kind, payload, request.form["rationale"])
        else:
            abort(404)
        flash(
            {
                "assign": "Assignment saved.",
                "note": "Evidence note recorded.",
                "propose": "Proposal sent to review.",
                "decide": "Decision recorded.",
            }[action]
        )
        return redirect(url_for("view", ref=ref), 303)

    @app.get("/report")
    def report():
        return render_template("report.html", report=book.report())

    @app.get("/matches")
    def matches():
        queue = book.desk()
        rows = [group for group in queue["groups"] if group["result"] == "MATCHED"]
        page = requested_page()
        return render_template(
            "matches.html", rows=rows[(page - 1) * 40 : page * 40], count=len(rows), page=page
        )

    @app.get("/matches/<ref>")
    def match_view(ref):
        return render_template("match.html", row=book.matched(ref))

    @app.get("/report.json")
    def report_export():
        return Response(
            packed(book.report()) + "\n",
            mimetype="application/json",
            headers={"Content-Disposition": 'attachment; filename="reconciliation.json"'},
        )

    @app.get("/audit.json")
    def audit():
        if g.actor[1] not in ("checker", "auditor"):
            abort(403)
        return Response(
            packed(book.audit()) + "\n",
            mimetype="application/json",
            headers={"Content-Disposition": 'attachment; filename="case-audit.json"'},
        )

    return app


def requested_page():
    raw = request.args.get("page", "1")
    return max(1, int(raw)) if raw.isascii() and raw.isdigit() and len(raw) <= 5 else 1
