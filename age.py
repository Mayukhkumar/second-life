"""Age verification: dates, evidence, lab reports, discrepancies and reviews for every material passport.

Owners submit. Only an engineer or admin with no stake in the batch can review, and every step is kept in age_reviews.
"""
import hashlib
import io
import json
import secrets
from datetime import date

from flask import Response, abort, flash, g, redirect, render_template, request, send_from_directory, url_for
from PIL import Image

import ai
import passport_pdf
from app import (DATA, PASSPORT, UPLOADS, app, choice, db, get_or_404, history, log, login_required, notify, notify_staff, one, photos, qr_code,
                 rows, run, text)
from logic import (DATING, DISCLAIMERS, EVENTS, KINDS, MATERIALS, SOURCES, batch_code, between, check_dates, show_date, show_range, span, years_old)

EVIDENCE = DATA / "evidence"
EVIDENCE.mkdir(exist_ok=True)
MAX_FILE = 10 * 1024 * 1024
MAX_FILES = 20  # per batch, the free host has little disk
STAFF = ("engineer", "admin")
LABELS = {"verified": "Verified", "estimated": "Estimated", "unknown": "Unknown"}
CHECKS = ["Checked the original document", "Confirmed with the laboratory", "Confirmed with the manufacturer", "Inspected the marking on the material",
          "Dating analysis by a laboratory", "Documented estimate", "Not enough evidence"]

app.jinja_env.filters.update(date=show_date)
app.jinja_env.globals.update(show_range=show_range, LABELS=LABELS)


# --- reading

def current_dates(assessment_id):
    """The newest record of each kind, with the sentence shown to readers."""
    found = dict.fromkeys(KINDS)
    for r in rows("SELECT r.*, u.role reviewer_role FROM age_records r LEFT JOIN users u ON u.id=r.reviewer_id WHERE r.assessment_id=? ORDER BY r.id", assessment_id):
        r["value"] = {"known": show_range(r["earliest"], r["latest"]) if r["earliest"] else "", "never": "Never installed", "unknown": "Not known"}[r["state"]]
        r["shown"] = r["value"]
        if r["status"] == "unknown" and r["state"] != "unknown":
            stated = "Stated as never installed" if r["state"] == "never" else f"Stated as {r['value']}"
            r["shown"] = f"{stated}, {'not enough evidence' if r['reviewer_id'] else 'not checked'}"
        found[r["kind"]] = r
    return found


def stakes(a):
    """(may view, may submit, may review) for the signed-in user."""
    uid, staff = g.user["id"], g.user["role"] in STAFF
    holder = uid == (a["owner_id"] or a["user_id"])  # no single owner once a batch is split, so the seller keeps it
    return staff or holder, holder, staff and uid not in (a["user_id"], a["owner_id"])


def batch(id, need=0):
    a = get_or_404("SELECT * FROM assessments WHERE id=?", id)
    allowed = stakes(a)
    if not allowed[0]:
        abort(404)
    if not allowed[need]:
        abort(403, "Only the current owner can add to this batch." if need == 1 else "Only an engineer or admin who does not own this batch can review it.")
    return a


def may_open(file, a):
    return g.user["id"] in (file["user_id"], a["owner_id"]) or g.user["role"] in STAFF


def reports_of(id):
    return rows("""SELECT l.*, u.role reviewer_role FROM lab_reports l LEFT JOIN users u ON u.id=l.reviewer_id WHERE l.assessment_id=? ORDER BY l.id""", id)


def findings_of(id):
    return [{**f, "possible": json.loads(f["possible"])} for f in rows("""SELECT d.*, l.status report_status, u.role reviewer_role FROM discrepancies d
        LEFT JOIN lab_reports l ON l.id=d.report_id LEFT JOIN users u ON u.id=d.reviewer_id WHERE d.assessment_id=? ORDER BY d.status!='open', d.id""", id)]


def age_view(a, public):
    """Everything the page, the public tab and the PDF show. With public=True nothing private or unreviewed is in it."""
    dates, reports, findings = current_dates(a["id"]), reports_of(a["id"]), findings_of(a["id"])
    waiting = sum(r["status"] == "pending" for r in reports)
    accepted = [r for r in reports if r["status"] == "accepted"]
    if public:
        reports = accepted
        # An AI note is only a suggestion until a reviewer has dealt with it, and report details stay private until accepted.
        findings = [f for f in findings if (f["status"] == "resolved" or (f["status"] == "open" and f["found_by"] == "rule"))
                    and (not f["report_id"] or f["report_status"] == "accepted")]
    else:
        findings = [f for f in findings if f["status"] != "cleared"]
    made = dates["manufactured"]
    known = made and made["state"] == "known" and made["status"] != "unknown"
    line = [dict(date=r["earliest"], label=KINDS[k].replace(" date", ""), value=r["value"], status=r["status"]) for k, r in dates.items() if r and r["state"] == "known"]
    line += [dict(date=e["date"], label=EVENTS[e["kind"]], value=show_date(e["date"]), status="unknown", notes="" if public else e["notes"])
             for e in rows("SELECT * FROM lifecycle_events WHERE assessment_id=?", a["id"])]
    line += [dict(date=r["report_date"], label=f"Laboratory report, {r['lab']}", value=show_date(r["report_date"]), status="accepted") for r in accepted]
    trail = "SELECT r.*, u.name, u.role FROM age_reviews r JOIN users u ON u.id=r.user_id WHERE r.assessment_id=?" + (" AND r.public=1" if public else "")
    return dict(
        a=a, code=batch_code(a["id"]), dates=dates, reports=reports, waiting=waiting, findings=findings, assessed=accepted[-1]["report_date"] if accepted else "",
        age=years_old(made["earliest"], made["latest"], date.today()) if known else "Unknown", age_status=made["status"] if known else "unknown",
        methods=[DATING[r["method"]] for r in rows("SELECT method FROM dating_recommendations WHERE assessment_id=? ORDER BY id", a["id"])],
        line=sorted(line, key=lambda e: between(e["date"], e["date"])), trail=rows(trail + " ORDER BY r.id", a["id"]), disclaimers=DISCLAIMERS, KINDS=KINDS)


@app.get("/passport/<token>/age")
def passport_age(token):
    a = get_or_404(PASSPORT, token)
    return render_template("passport_age.html", manage=bool(g.user) and stakes(a)[0], **age_view(a, public=True))


@app.get("/passport/<token>/passport.pdf")
def passport_file(token):
    """Made to be passed on, so it never holds names, whoever downloads it."""
    a = get_or_404(PASSPORT, token)
    owner = "Split between several buyers" if not a["owner_id"] else "The seller" if a["owner_id"] == a["user_id"] else "A buyer"
    png = io.BytesIO()
    qr_code(token).save(png, kind="png", scale=8, border=2)
    pdf = passport_pdf.build(age_view(a, public=True), owner, history(a["id"]), [UPLOADS / p for p in photos(a["id"])[:3]], png,
                             url_for("passport", token=token, _external=True))
    return Response(pdf, mimetype="application/pdf", headers={"Content-Disposition": f'attachment; filename="{batch_code(a["id"])}-passport.pdf"'})


@app.get("/app/assessments/<int:id>/age")
@login_required
def age_page(id):
    a = batch(id)
    _, submit, review = stakes(a)
    view = age_view(a, public=False)
    files = {f["id"]: f for f in rows("SELECT * FROM evidence WHERE assessment_id=?", id) if may_open(f, a)}
    return render_template("age.html", submit=submit, review=review, files=files, SOURCES=SOURCES, EVENTS=EVENTS, CHECKS=CHECKS, ai_on=ai.ready(), **view)


@app.get("/app/evidence/<int:id>")
@login_required
def evidence(id):
    f = get_or_404("SELECT * FROM evidence WHERE id=?", id)
    if not may_open(f, one("SELECT * FROM assessments WHERE id=?", f["assessment_id"])):
        abort(404)
    suffix = f["filename"][f["filename"].rindex("."):]
    reply = send_from_directory(EVIDENCE, f["filename"], mimetype=f["mime"], as_attachment=True, download_name=f"{batch_code(f['assessment_id'])}-document-{id}{suffix}")
    reply.headers.update({"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
    return reply


# --- submitting

def note(a, action, detail, reason="", public=False):
    run("INSERT INTO age_reviews(assessment_id,action,detail,reason,public,user_id) VALUES(?,?,?,?,?,?)", a["id"], action, detail, reason, int(public), g.user["id"])


def read_file(name):
    """(bytes, mime, suffix, original name) after checking what the file really is, or None when no file was sent."""
    f = request.files.get(name)
    if not f or not f.filename:
        return None
    data = f.stream.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        abort(400, "The file is larger than 10 MB.")
    if data.startswith(b"%PDF-") and b"%%EOF" in data[-2048:]:
        return data, "application/pdf", ".pdf", f.filename[:200]
    try:
        image = Image.open(io.BytesIO(data), formats=("JPEG", "PNG"))
        image.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        abort(400, "That file is not a PDF, JPG or PNG we can read.")
    return data, f"image/{image.format.lower()}", {"JPEG": ".jpg", "PNG": ".png"}[image.format], f.filename[:200]


def save_file(a, file):
    """Keeps the original bytes, with a fingerprint, because this is evidence. Call it after all other input is checked."""
    if one("SELECT COUNT(*) n FROM evidence WHERE assessment_id=?", a["id"])["n"] >= MAX_FILES:
        abort(400, f"A batch can hold at most {MAX_FILES} documents.")
    data, mime, suffix, original = file
    name = secrets.token_hex(16) + suffix
    (EVIDENCE / name).write_bytes(data)
    return run("INSERT INTO evidence(assessment_id,filename,original_name,mime,size,sha256,user_id) VALUES(?,?,?,?,?,?,?)",
               a["id"], name, original, mime, len(data), hashlib.sha256(data).hexdigest(), g.user["id"]).lastrowid


def day(name, label, required=False, future=False):
    value = text(name, 10)
    if required and not value:
        abort(400, f"Please fill in: {label.lower()}.")
    if value and not span(value):
        abort(400, f"{label}: write a date as 2004, 2004-06 or 2004-06-15.")
    if value and not future and (span(value)[0] > date.today() or span(value)[0].year < 1000):
        abort(400, f"{label} must be in the past.")
    return value


def problems(a):
    given = {**a, "age": json.loads(a["answers"])["age"], "assessed": a["created"][:10]}
    return check_dates(given, current_dates(a["id"]), [r for r in reports_of(a["id"]) if r["status"] != "rejected"], date.today())


def check(a):
    """Run the fixed rules again. Findings that no longer apply are cleared, and answered ones stay answered."""
    run("UPDATE discrepancies SET status='cleared' WHERE assessment_id=? AND found_by='rule' AND status='open'", a["id"])
    for f in problems(a):
        run("""INSERT INTO discrepancies(assessment_id,report_id,found_by,code,title,involved,explanation,possible,action) VALUES(?,?,'rule',?,?,?,?,?,?)
            ON CONFLICT(assessment_id, code, involved) DO UPDATE SET status='open' WHERE status='cleared'""",
            a["id"], f["report_id"], f["code"], f["title"], f["involved"], f["explanation"], json.dumps(f["possible"]), f["action"])


def done(a, message):
    check(a)
    db().commit()
    flash(message)
    return redirect(url_for("age_page", id=a["id"]))


def tell_staff(a):
    notify_staff(f"Age evidence to review: {a['title']}", url_for("age_page", id=a["id"]), STAFF)


@app.post("/app/assessments/<int:id>/age/dates")
@login_required
def add_date(id):
    a = batch(id, 1)
    kind, state = choice("kind", KINDS), choice("state", ("known", "unknown", "never"))
    if state == "never" and kind != "installed":
        abort(400, "Only the installation date can be marked as never installed.")
    earliest = latest = None
    if state == "known":
        earliest = day("earliest", "Date", True)
        latest = day("latest", "Latest date") or earliest
        if span(latest)[1] < span(earliest)[0]:
            abort(400, "The latest date is before the earliest date.")
    source = choice("source", SOURCES) if state != "unknown" else ""
    notes, file = text("notes", 1000), read_file("document")
    run("INSERT INTO age_records(assessment_id,kind,state,earliest,latest,source,notes,evidence_id,user_id) VALUES(?,?,?,?,?,?,?,?,?)",
        id, kind, state, earliest, latest, source, notes, save_file(a, file) if file else None, g.user["id"])
    note(a, "Submitted", f"{KINDS[kind]}: {current_dates(id)[kind]['value']}" + (f" ({source.lower()})" if source else ""))
    if state == "unknown":
        return done(a, f"{KINDS[kind]} saved as not known.")
    tell_staff(a)
    return done(a, f"{KINDS[kind]} saved. It shows as Unknown until a reviewer has checked the evidence.")


@app.post("/app/assessments/<int:id>/age/events")
@login_required
def add_event(id):
    a = batch(id, 1)
    kind, when = choice("kind", EVENTS), day("date", "Date", True)
    run("INSERT INTO lifecycle_events(assessment_id,kind,date,notes,user_id) VALUES(?,?,?,?,?)", id, kind, when, text("notes", 500), g.user["id"])
    note(a, "Added event", f"{EVENTS[kind]}, {show_date(when)}")
    return done(a, "Event added to the timeline.")


def report_fields(required):
    r = dict(lab=text("lab", 120, required), reference=text("reference", 80, required), sample_id=text("sample_id", 80, required), method=text("method", 120, required),
             report_date=day("report_date", "Report date", required, future=True), findings=text("findings", 1500, required),
             material=choice("material", ("", *MATERIALS)), dated_from=day("dated_from", "Dated from"), dated_to=day("dated_to", "Dated to"))
    if r["dated_from"] and r["dated_to"] and span(r["dated_to"])[1] < span(r["dated_from"])[0]:
        abort(400, "The end of the laboratory's date range is before its start.")
    return r


@app.post("/app/assessments/<int:id>/age/reports")
@login_required
def add_report(id):
    a = batch(id, 1)
    use_ai = ai.ready() and "read" in request.form
    fields, file = report_fields(not use_ai), read_file("document")
    if not file:
        abort(400, "Choose the report file first.")
    file_id = save_file(a, file)
    rid = run(f"INSERT INTO lab_reports(assessment_id,evidence_id,user_id,{','.join(fields)}) VALUES(?,?,?{',?' * len(fields)})",
              id, file_id, g.user["id"], *fields.values()).lastrowid
    note(a, "Uploaded", "Laboratory report")
    tell_staff(a)
    db().commit()  # the upload is safe before the slow AI call
    message = "Report uploaded. It stays pending until a reviewer has checked it."
    if use_ai:
        stored = one("SELECT * FROM evidence WHERE id=?", file_id)
        read = ai.read_report(EVIDENCE / stored["filename"], stored["mime"])
        run("UPDATE lab_reports SET extracted=? WHERE id=?", json.dumps(read), rid)
        if "error" in read:
            message += f" {read['error']} The reviewer will fill in the missing details from the document."
        else:
            for key, limit in dict(lab=120, reference=80, sample_id=80, material=20, method=120, report_date=10, findings=1500, dated_from=10, dated_to=10).items():
                value = read[key].strip()[:limit]
                if key in ("report_date", "dated_from", "dated_to") and not span(value):
                    value = ""
                if value and not fields[key]:  # what the uploader typed wins
                    run(f"UPDATE lab_reports SET {key}=? WHERE id=?", value, rid)
            message += " AI filled in the details it could read." if read["is_lab_report"] else " AI thinks this may not be a laboratory report."
    return done(a, message)


@app.post("/app/assessments/<int:id>/age/compare")
@login_required
def compare(id):
    a = batch(id)
    if not any(stakes(a)[1:]):
        abort(403, "Only the current owner or a reviewer can do this.")
    if not ai.ready():
        abort(400, "AI is off: no Claude API key is set up.")
    v = age_view(a, public=False)
    record = [f"Batch {v['code']}, {MATERIALS[a['material']]['label']}"]
    record += [f"{KINDS[k]}: " + (f"{r['value']}, source: {r['source']}, notes: {r['notes']}" if r else "not given") for k, r in v["dates"].items()]
    record += [f"Event: {e['label']}, {e['value']} {e.get('notes', '')}" for e in v["line"]] + [f"Passport history {e['created'][:10]}: {e['text']}" for e in history(id)]
    record += [f"Lab report {r['reference']} from {r['lab']}, sample {r['sample_id']}, {r['method']}, {r['report_date']}: {r['findings']}" for r in v["reports"]]
    record += [f"Already found: {f['title']}. {f['involved']}" for f in v["findings"] if f["found_by"] == "rule"]
    files = [(EVIDENCE / f["filename"], f["mime"]) for f in rows("SELECT * FROM evidence WHERE assessment_id=? ORDER BY id DESC LIMIT 5", id) if may_open(f, a)]
    reply = ai.compare_documents("\n".join(record), files)
    if "error" in reply:
        flash(reply["error"])
        return redirect(url_for("age_page", id=id))
    run("UPDATE discrepancies SET status='cleared' WHERE assessment_id=? AND found_by='ai' AND status='open'", id)
    conflicts = reply["conflicts"][:6]
    for c in conflicts:
        run("""INSERT INTO discrepancies(assessment_id,found_by,code,title,involved,explanation,possible,action) VALUES(?,'ai',?,?,?,?,?,?)
            ON CONFLICT(assessment_id, code, involved) DO UPDATE SET status='open' WHERE status='cleared'""",
            id, "ai " + c["title"][:120], c["title"][:120], c["involved"][:500], c["explanation"][:1000], json.dumps(c["possible"][:5]), c["action"][:500])
    count = f"{len(conflicts)} possible conflict{'s' if len(conflicts) != 1 else ''}"
    note(a, "Compared with AI", count)
    return done(a, f"AI found {count}. A reviewer has to check each one." if conflicts else "AI found no further conflicts. That does not prove the documents are genuine.")


# --- reviewing

def reviewed(a, message):
    log(a["id"], message)
    notify(a["owner_id"] or a["user_id"], f"{message}: {a['title']}", url_for("age_page", id=a["id"]))


def not_mine(item):
    if item["user_id"] == g.user["id"]:
        abort(403, "Someone else has to review what you submitted.")


@app.get("/admin/age")
@login_required(roles=STAFF)
def admin_age():
    return render_template("admin_age.html", items=rows("""SELECT * FROM (SELECT a.id, a.title, a.material, a.quantity, a.user_id, a.owner_id,
        (SELECT COUNT(*) FROM age_records r WHERE r.assessment_id=a.id AND r.reviewer_id IS NULL AND r.state!='unknown'
            AND r.id=(SELECT MAX(id) FROM age_records x WHERE x.assessment_id=a.id AND x.kind=r.kind)) dates,
        (SELECT COUNT(*) FROM lab_reports l WHERE l.assessment_id=a.id AND l.status='pending') reports,
        (SELECT COUNT(*) FROM discrepancies d WHERE d.assessment_id=a.id AND d.status='open' AND d.code!='missing') findings
        FROM assessments a) WHERE dates+reports+findings>0 ORDER BY id"""))


@app.post("/admin/age/dates/<int:id>")
@login_required(roles=STAFF)
def review_date(id):
    r = get_or_404("SELECT * FROM age_records WHERE id=?", id)
    a = batch(r["assessment_id"], 2)
    not_mine(r)
    now = current_dates(a["id"])[r["kind"]]
    if now["id"] != id:
        abort(409, "A newer date has been submitted. Go back and review that one.")
    status, method, reason = choice("status", LABELS), choice("method", CHECKS), text("reason", 500, True)
    if status != "unknown" and r["state"] == "unknown":
        abort(400, "There is no date to verify.")
    if status != "unknown" and method == "Not enough evidence":
        abort(400, "Choose how the date was checked.")
    if status == "verified":
        if not r["evidence_id"] and not one("SELECT 1 FROM lab_reports WHERE assessment_id=? AND status='accepted'", a["id"]):
            abort(400, "A verified date needs a supporting document or an accepted laboratory report.")
        if any(p["code"].startswith("order") and r["kind"] in p["code"] for p in problems(a)):
            abort(409, "This date contradicts another date, so it cannot be verified until one of them is corrected.")
    run("UPDATE age_records SET status=?, method=?, uncertainty=?, reviewer_id=?, reviewed=CURRENT_TIMESTAMP WHERE id=?",
        status, method, text("uncertainty", 200), g.user["id"], id)
    note(a, f"Marked {LABELS[status]}", f"{KINDS[r['kind']]}: {now['value']}. {method}.", reason, public=True)
    reviewed(a, f"{KINDS[r['kind']]} marked {LABELS[status].lower()}")
    return done(a, f"{KINDS[r['kind']]} marked {LABELS[status].lower()}.")


@app.post("/admin/age/reports/<int:id>")
@login_required(roles=STAFF)
def review_report(id):
    r = get_or_404("SELECT * FROM lab_reports WHERE id=?", id)
    a = batch(r["assessment_id"], 2)
    not_mine(r)
    verdict, reason = choice("verdict", ("accepted", "rejected")), text("reason", 500, True)
    accepted = verdict == "accepted"
    if accepted and "compared" not in request.form:
        abort(400, "Confirm that you compared the details with the document.")
    fields = report_fields(True) if accepted else {k: r[k] for k in ("lab",)}
    if not run(f"UPDATE lab_reports SET {','.join(k + '=?' for k in fields)}, status=?, reason=?, reviewer_id=?, reviewed=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",
               *fields.values(), verdict, reason, g.user["id"], id).rowcount:
        abort(409, "This report has already been reviewed.")
    changed = [f'{k.replace("_", " ")} was "{r[k]}", now "{v}"' for k, v in fields.items() if v != r[k]]
    if changed:
        note(a, "Corrected", "Laboratory report: " + "; ".join(changed))
    note(a, f"Report {verdict}", f"Laboratory report {fields['reference']}." if accepted else "Laboratory report.", reason, public=accepted)
    reviewed(a, "Laboratory report " + ("accepted" if accepted else "not accepted"))
    return done(a, f"Report {verdict}. No date was changed: review the dates separately.")


@app.post("/admin/age/findings/<int:id>")
@login_required(roles=STAFF)
def review_finding(id):
    f = get_or_404("SELECT * FROM discrepancies WHERE id=?", id)
    a = batch(f["assessment_id"], 2)
    status, reason = choice("status", ("resolved", "dismissed")), text("reason", 500, True)
    if not run("UPDATE discrepancies SET status=?, resolution=?, reviewer_id=?, reviewed=CURRENT_TIMESTAMP WHERE id=? AND status='open'",
               status, reason, g.user["id"], id).rowcount:
        abort(409, "This discrepancy has already been reviewed.")
    note(a, f"Discrepancy {status}", f["title"] + ".", reason)  # the finding itself shows the answer on the passport
    return done(a, f"Discrepancy {status}.")
