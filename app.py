"""Step 3a. The review app. Run it with:  ./run.sh   then open http://localhost:5057

A reviewer sees every proposed CRM change with its evidence and approves or
rejects it. Approve -> the change is written to the CRM through the API.
Reject -> nothing is written, and the finding is never proposed again.
"""
from flask import Flask, redirect, render_template, request, url_for, flash
from bellhaven import apply, config, pipeline, store
from bellhaven.crm import CRM

app = Flask(__name__)
app.secret_key = "local-review-app"


@app.context_processor
def _links():
    return {"crm_url": config.crm_browser_url()}

KIND_LABELS = {
    "chow_new_account": "Change of ownership: billing hold, new account",
    "chow_link_existing": "Change of ownership: billing hold, link to existing account",
    "reparent": "Wrong parent: move under Bellhaven",
    "update_fields": "Outdated name or details",
    "mark_duplicate": "Duplicate accounts",
    "duplicate_needs_review": "Same address, needs a person to decide",
    "create_account": "On the website, missing from the CRM",
    "flag_stale": "Under Bellhaven in the CRM, not on the website",
    "contact_update": "Administrator on the website is not a CRM contact",
    "address_review": "Low confidence",
}


def grouped(proposals):
    groups = {}
    for p in proposals:
        groups.setdefault(KIND_LABELS.get(p["kind"], p["kind"]), []).append(p)
    order = list(KIND_LABELS.values())
    return sorted(groups.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 99)


@app.get("/")
def queue():
    db = store.connect()
    return render_template("queue.html", groups=grouped(store.list_by_status(db, "pending")),
                           counts=_counts(db), run=store.last_run(db), tab="queue")


@app.get("/matched")
def matched():
    db = store.connect()
    return render_template("matched.html", items=store.list_by_status(db, "info"),
                           counts=_counts(db), run=store.last_run(db), tab="matched")


@app.get("/history")
def history():
    db = store.connect()
    items = sorted(store.list_by_status(db, "approved", "rejected", "failed"),
                   key=lambda p: p["decided_at"] or "", reverse=True)
    return render_template("history.html", items=items, counts=_counts(db), run=store.last_run(db), tab="history")


@app.post("/decide/<key>")
def decide(key):
    db = store.connect()
    proposal = store.get(db, key)
    decision, note = request.form["decision"], request.form.get("note", "").strip()
    if not proposal or proposal["status"] not in ("pending", "failed"):
        flash("That proposal was already decided.", "warn")
    elif decision == "reject":
        store.decide(db, key, "rejected", note)
        flash(f'Rejected: {proposal["title"]}. Nothing was written to the CRM.', "ok")
    elif decision == "approve":
        try:
            steps = apply.apply_proposal(db, CRM(), proposal)
            saved = (store.get(db, key)["result"] or {}).get("saved", {})
            store.decide(db, key, "approved", note, {"steps": steps, "saved": saved})
            flash(f'Approved and written to the CRM: {proposal["title"]} ({len(steps)} API call(s)).', "ok")
        except Exception as e:  # show the reviewer exactly what went wrong; keep it retryable
            partial = store.get(db, key)["result"]
            store.decide(db, key, "failed", note, {**(partial or {}), "error": str(e)})
            flash(f"Not applied: {e}", "warn")
    return redirect(request.referrer or url_for("queue"))


@app.post("/run")
def run_now():
    try:
        s = pipeline.run()
        flash(f'Pipeline ran: {s["locations"]} locations, {s["accounts"]} accounts. New for review: {s["new"]}. '
              f'Still waiting: {s["pending"]}. Already decided and skipped: {s["decided"]}. Withdrawn: {s["withdrawn"]}.', "ok")
    except SystemExit as e:
        flash(str(e), "warn")
    return redirect(url_for("queue"))


def _counts(db):
    rows = db.execute("SELECT status, COUNT(*) n FROM proposals GROUP BY status").fetchall()
    c = {r["status"]: r["n"] for r in rows}
    return {"pending": c.get("pending", 0), "matched": c.get("info", 0),
            "decided": c.get("approved", 0) + c.get("rejected", 0) + c.get("failed", 0)}


if __name__ == "__main__":
    app.run(port=5057, debug=False)
