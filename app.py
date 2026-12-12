import json
import os
import re
import secrets
import sqlite3
import sys
import time
from functools import wraps
from pathlib import Path

import segno
from flask import Flask, abort, flash, g, redirect, render_template, request, send_from_directory, session, url_for
from markupsafe import Markup
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

import ai
from logic import (CITIES, GRADES, INDICATORS, MATERIALS, QUESTIONS, TRADES, assess, batch_code, grade, haul_radius, km, match,
                   price_range, score_answers, dating_methods, template_plan)

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("SECOND_LIFE_DATA") or ROOT / "instance").resolve()
UPLOADS = DATA / "uploads"
UPLOADS.mkdir(parents=True, exist_ok=True)
DB = DATA / "second-life.db"
MAX_PHOTOS = 5
KEY = DATA / "anthropic.key"
if KEY.exists():
    os.environ.setdefault("ANTHROPIC_API_KEY", KEY.read_text().strip())
STATUS = {"reusable": "Potentially reusable", "needs_inspection": "Needs inspection", "not_recommended": "Not recommended"}

app = Flask(__name__)


def secret_key():
    path = DATA / "secret.key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text()


app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secret_key(), MAX_CONTENT_LENGTH=60 * 1024 * 1024,
    SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=bool(os.environ.get("HTTPS_ONLY")))


# --- database

if not DB.exists():
    setup = sqlite3.connect(DB)
    setup.executescript((ROOT / "schema.sql").read_text())
    setup.close()
else:
    # Databases made before workers could ask for jobs.
    setup = sqlite3.connect(DB)
    if "project_id" not in [c[1] for c in setup.execute("PRAGMA table_info(requests)")]:
        setup.executescript("""ALTER TABLE requests ADD COLUMN project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL;
            CREATE UNIQUE INDEX one_application ON requests(from_id, project_id);""")
    setup.close()
setup = sqlite3.connect(DB)
for name in ("schema_age.sql", "schema_chat.sql"):
    setup.executescript((ROOT / name).read_text())
setup.executemany("INSERT OR IGNORE INTO dating_recommendations(assessment_id,method) VALUES(?,?)",
                  [(id, m) for id, material in setup.execute("SELECT id, material FROM assessments").fetchall() for m in dating_methods(material)])
setup.commit()
setup.close()


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB, timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def close_db(_):
    if "db" in g:
        g.db.close()


def rows(sql, *args):
    return [dict(r) for r in db().execute(sql, args)]


def one(sql, *args):
    row = db().execute(sql, args).fetchone()
    return dict(row) if row else None


def run(sql, *args):
    return db().execute(sql, args)


def get_or_404(sql, *args):
    return one(sql, *args) or abort(404)


# --- requests, sessions and forms

@app.before_request
def load_user():
    g.user = one("SELECT * FROM users WHERE id=? AND active=1", session["uid"]) if "uid" in session else None
    if request.method == "POST" and not secrets.compare_digest(
            request.form.get("csrf", "").encode(), session.get("csrf", secrets.token_hex()).encode()):
        abort(400, "This form has expired. Go back, reload the page and try again.")


@app.context_processor
def helpers():
    session.setdefault("csrf", secrets.token_hex(16))
    user = g.get("user")
    unread = one("SELECT COUNT(*) n FROM notifications WHERE user_id=? AND seen=0", user["id"])["n"] if user else 0
    return dict(user=user, unread=unread, MATERIALS=MATERIALS, CITIES=CITIES, TRADES=TRADES, STATUS=STATUS, grade=grade,
                GRADES=[x for x, _ in GRADES], csrf=Markup('<input type="hidden" name="csrf" value="{}">').format(session["csrf"]))


@app.template_filter("inr")
def inr(n):
    """Indian digit grouping: 1234567 -> ₹12,34,567."""
    digits = str(int(n))
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return "₹" + ",".join(groups + [tail])


@app.errorhandler(HTTPException)
def http_error(e):
    return render_template("error.html", e=e), e.code


def login_required(view=None, *, roles=("user", "engineer", "admin")):
    if view is None:
        return lambda v: login_required(v, roles=roles)

    @wraps(view)
    def guarded(*args, **kwargs):
        if not g.user:
            return redirect(url_for("login", next=request.path if request.method == "GET" else None))
        if g.user["role"] not in roles:
            abort(403, "Your account does not have access to this page.")
        return view(*args, **kwargs)
    return guarded


def text(name, limit=200, required=False):
    value = request.form.get(name, "").strip()[:limit]
    if required and not value:
        abort(400, f"Please fill in: {name.replace('_', ' ')}.")
    return value


def number(name, lo, hi, default=None, source=None):
    label = name.replace("_", " ").capitalize()
    raw = (request.form if source is None else source).get(name, "").strip()
    if not raw and default is not None:
        return default
    try:
        value = int(raw)
    except ValueError:
        abort(400, f"{label} must be a whole number.")
    if not lo <= value <= hi:
        abort(400, f"{label} must be between {lo} and {hi}.")
    return value


def choice(name, allowed):
    value = request.form.get(name, "")
    if value not in allowed:
        abort(400, f"Please choose a valid {name.replace('_', ' ')}.")
    return value


def place():
    """City from the form, with an optional device position rounded to about a kilometre."""
    city = choice("city", CITIES)
    lat, lon = CITIES[city]
    try:
        exact = round(float(request.form["lat"]), 2), round(float(request.form["lon"]), 2)
        if km(*exact, lat, lon) <= 150:  # a stale position from another city loses to the city itself
            lat, lon = exact
    except (KeyError, ValueError):
        pass
    return city, lat, lon


def notify(user_id, message, link):
    run("INSERT INTO notifications(user_id,text,link) VALUES(?,?,?)", user_id, message, link)


def notify_staff(message, link, roles):
    for u in rows("SELECT id, role FROM users WHERE role!='user' AND active=1"):
        if u["role"] in roles:
            notify(u["id"], message, link)


def log(assessment_id, message):
    run("INSERT INTO events(assessment_id,text) VALUES(?,?)", assessment_id, message)


# --- public pages

LISTING = """SELECT l.*, a.title, a.material, a.score, a.token, a.made_year, a.answers, a.source, a.previous_use, a.quantity batch_quantity,
  u.name seller, u.city, u.lat, u.lon,
  (SELECT filename FROM photos p WHERE p.assessment_id=a.id ORDER BY p.id LIMIT 1) photo
  FROM listings l JOIN assessments a ON a.id=l.assessment_id JOIN users u ON u.id=l.seller_id """
LIVE = LISTING + "WHERE l.status='live' AND u.active=1 "
WORKERS = "SELECT id,name,trade,rate,work_radius,city,lat,lon FROM users WHERE kind='worker' AND active=1"


def with_distance(items, origin):
    for i in items:
        i["distance"] = km(*origin, i["lat"], i["lon"]) if origin else None
    return items


def origin_from_query():
    city = request.args.get("near", "")
    if g.user and city in ("", g.user["city"]):
        return g.user["city"], (g.user["lat"], g.user["lon"])
    return (city, CITIES[city]) if city in CITIES else ("", None)


def photos(assessment_id):
    return [r["filename"] for r in rows("SELECT filename FROM photos WHERE assessment_id=? ORDER BY id", assessment_id)]


PASSPORT = """SELECT a.*, o.name owner, l.id listing_id, l.status listing_status FROM assessments a LEFT JOIN users o ON o.id=a.owner_id
    LEFT JOIN listings l ON l.assessment_id=a.id WHERE a.token=?"""


def history(assessment_id, names=False):
    """Passport history. Visitors who are not signed in see roles instead of people's names."""
    events = rows("SELECT * FROM events WHERE assessment_id=? ORDER BY id", assessment_id)
    if not names:
        for e in events:
            e["text"] = re.sub(r"^Assessed by .*(: \d+/100, grade )", r"Assessed by the seller\1", e["text"], flags=re.S)
            e["text"] = re.sub(r"^Inspected by .*?(: (?:potentially reusable|not recommended)\. )", r"Inspected by an engineer\1", e["text"], flags=re.S)
            e["text"] = re.sub(r"^(\d+ of \d+ sold to ).* for reuse$", r"\1a buyer for reuse", e["text"], flags=re.S)
    return events


def qr_code(token):
    return segno.make(url_for("passport", token=token, _external=True), error="m")


def qr(token):
    return Markup(qr_code(token).svg_inline(scale=4, border=2, light="#fff"))


@app.get("/")
def landing():
    return render_template("landing.html", listings=rows(LIVE + "ORDER BY l.id DESC LIMIT 4"), stats=platform_stats())


@app.get("/about")
def about():
    return render_template("about.html")


@app.get("/how-it-works")
def how():
    return render_template("how.html", questions=QUESTIONS, indicators=INDICATORS)


@app.get("/marketplace")
def market():
    near, origin = origin_from_query()
    args = request.args
    items = with_distance(rows(LIVE), origin)
    need = number("quantity", 1, 10**6, 0, args)
    top = number("max_price", 0, 10**7, 0, args)
    radius = number("radius", 1, 5000, 0, args)
    floor = dict(GRADES).get(args.get("grade", ""), 0)
    words = args.get("q", "").lower().split()
    items = [i for i in items if args.get("material", "") in ("", i["material"]) and i["score"] >= floor
             and i["quantity"] >= need and (not top or i["price"] <= top)
             and (not radius or not origin or i["distance"] <= radius)
             and all(w in f"{i['title']} {i['description']} {i['material']}".lower() for w in words)]
    orders = {"near": lambda i: i["distance"] or 0, "price": lambda i: i["price"], "quality": lambda i: -i["score"], "new": lambda i: -i["id"]}
    sort = args.get("sort") if args.get("sort") in orders else ("near" if origin else "new")
    return render_template("market.html", items=sorted(items, key=orders[sort]), near=near, sort=sort)


@app.get("/marketplace/<int:id>")
def listing(id):
    item = get_or_404(LISTING + "WHERE l.id=?", id)
    mine = g.user and (g.user["id"] == item["seller_id"] or g.user["role"] == "admin")
    if item["status"] not in ("live", "sold") and not mine:
        abort(404)
    with_distance([item], (g.user["lat"], g.user["lon"]) if g.user else None)
    return render_template("listing.html", l=item, photos=photos(item["assessment_id"]),
                           radius=haul_radius(item["material"], item["quantity"], item["price"]),
                           score_rows=score_answers(item["material"], json.loads(item["answers"])))


@app.get("/passport/<token>")
def passport(token):
    a = get_or_404(PASSPORT, token)
    if a["owner"] and not g.user:
        a["owner"] = "The seller" if a["owner_id"] == a["user_id"] else "A buyer"
    return render_template("passport.html", a=a, age=QUESTIONS[0][3][json.loads(a["answers"])["age"]][0], photos=photos(a["id"]),
                           events=history(a["id"], names=bool(g.user)), dates=age.current_dates(a["id"]), code=batch_code(a["id"]), qr=qr(token))


@app.get("/photos/<name>")
def photo(name):
    return send_from_directory(UPLOADS, name, max_age=86400)


@app.get("/workers")
def workers():
    near, origin = origin_from_query()
    trade = request.args.get("trade", "")
    people = [p for p in with_distance(rows(WORKERS), origin)
              if trade in ("", p["trade"]) and (not origin or p["distance"] <= p["work_radius"])]
    return render_template("workers.html", people=sorted(people, key=lambda p: p["distance"] or 0), near=near, trade=trade)


# --- accounts

failures = {}  # shortcut: kept in memory for one process, move to the database when running several


def profile_fields():
    kind = choice("kind", ("individual", "company", "worker"))
    worker = (choice("trade", TRADES), number("rate", 0, 100000, 0), number("work_radius", 1, 500, 25)) if kind == "worker" else (None, None, None)
    return (text("name", 80, True), kind, text("phone", 20), *place(), *worker)


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        email, password = text("email", 200, True), request.form.get("password", "")
        fields = profile_fields()
        if "@" not in email or len(password) < 8:
            flash("Enter a valid email and a password of at least 8 characters.", "bad")
            return render_template("signup.html"), 400
        try:
            cur = run("INSERT INTO users(name,kind,phone,city,lat,lon,trade,rate,work_radius,email,pw_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      *fields, email, generate_password_hash(password))
        except sqlite3.IntegrityError:
            flash("That email already has an account. Log in instead.", "bad")
            return render_template("signup.html"), 400
        db().commit()
        session.clear()
        session["uid"] = cur.lastrowid
        return redirect(url_for("dashboard"))
    return render_template("signup.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        key = (request.remote_addr, text("email").lower())
        recent = [t for t in failures.get(key, []) if t > time.time() - 300]
        if len(recent) >= 8:
            abort(429, "Too many attempts. Wait five minutes and try again.")
        u = one("SELECT * FROM users WHERE email=?", text("email"))
        if u and check_password_hash(u["pw_hash"], request.form.get("password", "")):
            if not u["active"]:
                abort(403, "This account has been suspended.")
            failures.pop(key, None)
            session.clear()
            session["uid"] = u["id"]
            target = request.args.get("next", "")
            return redirect(target if target.startswith("/") and not target.startswith(("//", "/\\")) else url_for("dashboard"))
        failures[key] = recent + [time.time()]
        flash("Email or password is wrong.", "bad")
    return render_template("login.html")


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("landing"))


@app.route("/app/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        if "new_password" in request.form:
            if not check_password_hash(g.user["pw_hash"], request.form.get("password", "")):
                flash("Your current password is wrong.", "bad")
            elif len(request.form["new_password"]) < 8:
                flash("Use at least 8 characters for the new password.", "bad")
            else:
                run("UPDATE users SET pw_hash=? WHERE id=?", generate_password_hash(request.form["new_password"]), g.user["id"])
                flash("Password changed.")
        else:
            run("UPDATE users SET name=?,kind=?,phone=?,city=?,lat=?,lon=?,trade=?,rate=?,work_radius=? WHERE id=?", *profile_fields(), g.user["id"])
            flash("Settings saved.")
        db().commit()
        return redirect(url_for("settings"))
    return render_template("settings.html")


# --- dashboard and assessments

def stats_for(user_id=None):
    """Totals for one seller, or for the whole platform."""
    done = rows("""SELECT a.material, r.quantity, r.price FROM requests r JOIN listings l ON l.id=r.listing_id JOIN assessments a ON a.id=l.assessment_id
        WHERE r.status='accepted' AND (?1 IS NULL OR l.seller_id=?1)""", user_id)
    made = rows("SELECT material, quantity, score, status FROM assessments WHERE ?1 IS NULL OR user_id=?1", user_id)

    def weight(items):
        return {m: sum(i["quantity"] * MATERIALS[m]["kg"] for i in items if i["material"] == m) for m in MATERIALS}
    return dict(assessments=len(made), score=round(sum(a["score"] for a in made) / len(made)) if made else 0,
                by_status={s: sum(a["status"] == s for a in made) for s in STATUS}, assessed_kg=weight(made), saved_kg=weight(done),
                saved_total=sum(weight(done).values()), value=sum(r["quantity"] * r["price"] for r in done), sales=len(done))


def platform_stats():
    return dict(stats_for(), live=one("SELECT COUNT(*) n FROM listings WHERE status='live'")["n"], users=one("SELECT COUNT(*) n FROM users")["n"],
                workers=one("SELECT COUNT(*) n FROM users WHERE kind='worker'")["n"])


@app.get("/app/dashboard")
@login_required
def dashboard():
    uid = g.user["id"]
    if g.user["kind"] == "worker":
        jobs = jobs_for(g.user)
        return render_template("work.html", near=[j for j in jobs if j["distance"] <= g.user["work_radius"]],
            far=[j for j in jobs if j["distance"] > g.user["work_radius"]],
            waiting=one("SELECT COUNT(*) n FROM requests WHERE to_id=? AND status='pending'", uid)["n"])
    return render_template("dashboard.html", stats=stats_for(uid),
        recent=rows("SELECT * FROM assessments WHERE user_id=? ORDER BY id DESC LIMIT 5", uid),
        waiting=one("SELECT COUNT(*) n FROM requests WHERE to_id=? AND status='pending'", uid)["n"],
        live=one("SELECT COUNT(*) n FROM listings WHERE seller_id=? AND status='live'", uid)["n"],
        projects=rows("SELECT * FROM projects WHERE user_id=? ORDER BY id DESC LIMIT 3", uid))


@app.get("/app/assessments")
@login_required
def assessments():
    return render_template("assessments.html", items=rows("""SELECT a.*, l.status listing_status FROM assessments a
        LEFT JOIN listings l ON l.assessment_id=a.id WHERE a.user_id=? ORDER BY a.id DESC""", g.user["id"]))


def save_photos(files):
    """Re-encode every upload as a plain JPEG, which also strips GPS and other metadata."""
    files = [f for f in files if f.filename]
    if len(files) > MAX_PHOTOS:
        abort(400, f"Add at most {MAX_PHOTOS} photos.")
    images = []
    for f in files:
        try:
            image = ImageOps.exif_transpose(Image.open(f.stream)).convert("RGB")
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
            abort(400, f"{f.filename} is not a photo we can read. Use JPG, PNG or WebP.")
        image.thumbnail((1568, 1568))
        images.append(image)
    names = []
    for image in images:
        names.append(secrets.token_hex(12) + ".jpg")
        image.save(UPLOADS / names[-1], "JPEG", quality=85)
    return names


def save_assessment(user, material, answers, title, quantity, source="", previous_use="", made_year=None, names=()):
    report = ai.photo_report([UPLOADS / n for n in names], MATERIALS[material]["label"]) if names else None
    score, status, reasons = assess(material, answers, report)
    id = run("""INSERT INTO assessments(token,user_id,owner_id,title,material,quantity,source,previous_use,made_year,answers,ai,score,status,reasons)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", secrets.token_urlsafe(9), user["id"], user["id"], title, material, quantity, source, previous_use,
             made_year, json.dumps(answers), json.dumps(report) if report else None, score, status, json.dumps(reasons)).lastrowid
    for n in names:
        run("INSERT INTO photos(assessment_id,filename) VALUES(?,?)", id, n)
    for m in dating_methods(material):
        run("INSERT INTO dating_recommendations(assessment_id,method) VALUES(?,?)", id, m)
    log(id, f"Assessed by {user['name']}: {score}/100, grade {grade(score)}, {STATUS[status].lower()}")
    if status == "needs_inspection":
        notify_staff(f"Inspection needed: {title}", "/admin/inspections", ("admin", "engineer"))
    db().commit()
    return id


@app.route("/app/assessments/new", methods=["GET", "POST"])
@login_required
def new_assessment():
    if request.method == "POST":
        material = choice("material", MATERIALS)
        answers = {key: choice(key, options) for key, _, _, options in QUESTIONS if options}
        answers["condition"] = [i for i in INDICATORS if i in request.form.getlist("condition")]
        batch = dict(title=text("title", 100, True), quantity=number("quantity", 1, 10**6), source=text("source"), previous_use=text("previous_use"),
                     made_year=number("made_year", 1800, time.localtime().tm_year, 0) or None)
        names = save_photos(request.files.getlist("photos"))
        if not names:
            abort(400, "Add at least one photo of the batch.")
        return redirect(url_for("assessment", id=save_assessment(g.user, material, answers, names=names, **batch)))
    return render_template("assess_new.html", questions=QUESTIONS, indicators=INDICATORS, max_photos=MAX_PHOTOS, ai_on=ai.ready(), year=time.localtime().tm_year)


@app.post("/app/detect")
@login_required
def detect():
    """Name the material in one photo, for the first question of an assessment."""
    names = save_photos(request.files.getlist("photo")[:1])
    if not names:
        abort(400, "Choose a photo first.")
    try:
        report = ai.photo_report([UPLOADS / names[0]])
    finally:
        (UPLOADS / names[0]).unlink()
    if "error" not in report and report["shows_material"]:
        report["label"] = MATERIALS[report["material"]]["label"]
    return report


@app.get("/app/assessments/<int:id>")
@login_required
def assessment(id):
    a = get_or_404("SELECT a.*, u.name seller FROM assessments a JOIN users u ON u.id=a.user_id WHERE a.id=?", id)
    if a["user_id"] != g.user["id"] and g.user["role"] == "user":
        abort(404)
    answers = json.loads(a["answers"])
    comparable = [r["price"] for r in rows("""SELECT l.price FROM listings l JOIN assessments a ON a.id=l.assessment_id
        WHERE a.material=? AND l.status IN('live','sold') AND a.id!=?""", a["material"], id)]
    low, high = price_range(a["material"], a["score"], comparable)
    return render_template("assessment.html", a=a, ai=json.loads(a["ai"]) if a["ai"] else None, reasons=json.loads(a["reasons"]), photos=photos(id),
        score_rows=score_answers(a["material"], answers), indicators=[(label, points, k in answers["condition"]) for k, (label, points) in INDICATORS.items()],
        low=low, high=high, comparables=len(comparable), radius=haul_radius(a["material"], a["quantity"], (low + high) / 2), qr=qr(a["token"]),
        listing=one("SELECT * FROM listings WHERE assessment_id=?", id), events=rows("SELECT * FROM events WHERE assessment_id=? ORDER BY id", id))


@app.post("/app/assessments/<int:id>/list")
@login_required
def list_material(id):
    a = get_or_404("SELECT * FROM assessments WHERE id=? AND user_id=?", id, g.user["id"])
    if a["status"] != "reusable":
        abort(400, "Only material marked potentially reusable can be listed.")
    # A relisted batch keeps the quantity that is left after earlier sales.
    if not run("""INSERT INTO listings(assessment_id,seller_id,description,price,quantity) VALUES(?,?,?,?,?)
            ON CONFLICT(assessment_id) DO UPDATE SET description=excluded.description, price=excluded.price, status='pending'
            WHERE status IN('rejected','withdrawn')""", id, g.user["id"], text("description", 1000), number("price", 0, 10**7), a["quantity"]).rowcount:
        abort(409, "This batch is already listed.")
    log(id, "Submitted to the marketplace")
    notify_staff(f"Listing to review: {a['title']}", "/admin/listings", ("admin",))
    db().commit()
    flash("Sent for review. It goes live as soon as an admin approves it.")
    return redirect(url_for("my_listings"))


@app.get("/app/inventory")
@login_required
def inventory():
    uid = g.user["id"]
    return render_template("inventory.html",
        mine=rows("""SELECT a.*, COALESCE(l.quantity, a.quantity) left_qty, l.status listing_status FROM assessments a LEFT JOIN listings l ON l.assessment_id=a.id
            WHERE a.user_id=? AND COALESCE(l.quantity, a.quantity)>0 ORDER BY a.id DESC""", uid),
        bought=rows("""SELECT r.quantity, r.price, a.title, a.material, a.score, a.token, u.name seller FROM requests r JOIN listings l ON l.id=r.listing_id
            JOIN assessments a ON a.id=l.assessment_id JOIN users u ON u.id=l.seller_id WHERE r.from_id=? AND r.status='accepted' ORDER BY r.id DESC""", uid))


@app.get("/app/reports")
@login_required
def reports():
    return render_template("reports.html", stats=stats_for(g.user["id"]), platform=False)


@app.get("/app/notifications")
@login_required
def notifications():
    items = rows("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 100", g.user["id"])
    run("UPDATE notifications SET seen=1 WHERE user_id=?", g.user["id"])
    db().commit()
    return render_template("notifications.html", items=items)


# --- listings, purchases and hiring

@app.route("/app/my-listings", methods=["GET", "POST"])
@login_required
def my_listings():
    if request.method == "POST":
        l = get_or_404("SELECT * FROM listings WHERE id=? AND seller_id=?", number("id", 1, 2**53), g.user["id"])
        if l["status"] not in ("live", "pending"):
            abort(400, "This listing is closed.")
        if choice("action", ("price", "withdraw")) == "price":
            run("UPDATE listings SET price=? WHERE id=?", number("price", 0, 10**7), l["id"])
            flash("Price updated. Requests already sent keep the old price.")
        else:
            run("UPDATE listings SET status='withdrawn' WHERE id=?", l["id"])
            log(l["assessment_id"], "Withdrawn from the marketplace")
            flash("Listing withdrawn.")
        db().commit()
        return redirect(url_for("my_listings"))
    return render_template("my_listings.html", items=rows(LISTING + "WHERE l.seller_id=? ORDER BY l.id DESC", g.user["id"]))


@app.post("/marketplace/<int:id>/request")
@login_required
def request_material(id):
    l = get_or_404(LIVE + "AND l.id=?", id)
    if l["seller_id"] == g.user["id"]:
        abort(400, "This is your own listing.")
    run("INSERT INTO requests(listing_id,from_id,to_id,quantity,price,message) VALUES(?,?,?,?,?,?)", id, g.user["id"], l["seller_id"],
        number("quantity", 1, l["quantity"]), l["price"], text("message", 1000))
    notify(l["seller_id"], f"{g.user['name']} wants your {l['title']}", "/app/requests")
    db().commit()
    flash("Request sent. You get the seller's contact details once they accept.")
    return redirect(url_for("requests_page"))


@app.post("/workers/<int:id>/hire")
@login_required
def hire(id):
    w = get_or_404("SELECT * FROM users WHERE id=? AND kind='worker' AND active=1", id)
    if id == g.user["id"]:
        abort(400, "This is your own profile.")
    run("INSERT INTO requests(from_id,to_id,message) VALUES(?,?,?)", g.user["id"], id, text("message", 1000, True))
    notify(id, f"{g.user['name']} wants to hire you", "/app/requests")
    db().commit()
    flash(f"Request sent to {w['name']}.")
    return redirect(url_for("requests_page"))


def jobs_for(worker):
    """Posted projects that need this worker's trade, nearest first."""
    posted = rows("""SELECT p.id, p.name, p.description, p.plan, p.created, p.user_id, u.name owner, u.city, u.lat, u.lon, r.status applied
        FROM projects p JOIN users u ON u.id=p.user_id LEFT JOIN requests r ON r.project_id=p.id AND r.from_id=?1
        WHERE p.user_id!=?1 AND u.active=1 ORDER BY p.id DESC""", worker["id"])
    plans = [(p, json.loads(p["plan"])) for p in posted]
    return sorted(with_distance([p for p, plan in plans if plan.get("hiring") and worker["trade"] in plan["trades"]], (worker["lat"], worker["lon"])),
                  key=lambda j: j["distance"])


@app.post("/app/jobs/<int:id>/apply")
@login_required
def apply_for_job(id):
    job = next((j for j in jobs_for(g.user) if j["id"] == id), None) if g.user["kind"] == "worker" else None
    if not job:
        abort(404)
    try:
        run("INSERT INTO requests(from_id,to_id,message,project_id) VALUES(?,?,?,?)", g.user["id"], job["user_id"], text("message", 1000), id)
    except sqlite3.IntegrityError:
        abort(409, "You have already asked for this job.")
    notify(job["user_id"], f"{g.user['name']} ({g.user['trade'].lower()}) wants to work on {job['name']}", "/app/requests")
    db().commit()
    flash(f"Sent to {job['owner']}. You get their contact details once they accept.")
    return redirect(url_for("dashboard"))


@app.get("/app/requests")
@login_required
def requests_page():
    sql = """SELECT r.*, a.title, a.material, p.name project, u.name other, u.email, u.phone, u.city, u.trade, u.rate FROM requests r LEFT JOIN listings l ON l.id=r.listing_id
        LEFT JOIN assessments a ON a.id=l.assessment_id LEFT JOIN projects p ON p.id=r.project_id JOIN users u ON u.id={} WHERE {}=? ORDER BY r.id DESC"""
    return render_template("requests.html", received=rows(sql.format("r.from_id", "r.to_id"), g.user["id"]),
                           sent=rows(sql.format("r.to_id", "r.from_id"), g.user["id"]))


def complete_sale(listing_id, buyer_id, quantity):
    """Take the pieces off the listing and record the new owner. The caller commits."""
    # The quantity check and the subtraction are one statement, so two sales can never oversell a batch.
    if not run("""UPDATE listings SET status=CASE WHEN quantity=?1 THEN 'sold' ELSE status END, quantity=quantity-?1
            WHERE id=?2 AND status='live' AND quantity>=?1""", quantity, listing_id).rowcount:
        db().rollback()
        abort(409, "This listing is closed or does not have enough left.")
    a = one("SELECT a.*, l.quantity left_qty FROM assessments a JOIN listings l ON l.assessment_id=a.id WHERE l.id=?", listing_id)
    buyer = one("SELECT name FROM users WHERE id=?", buyer_id)["name"]
    if not a["left_qty"]:
        run("UPDATE assessments SET owner_id=? WHERE id=?", buyer_id if quantity == a["quantity"] else None, a["id"])
    log(a["id"], f"{quantity} of {a['quantity']} sold to {buyer} for reuse")


@app.post("/app/requests/<int:id>")
@login_required
def answer_request(id):
    r = get_or_404("SELECT * FROM requests WHERE id=? AND to_id=?", id, g.user["id"])
    status = choice("action", ("accepted", "declined"))
    if not run("UPDATE requests SET status=?, reply=? WHERE id=? AND status='pending'", status, text("reply", 1000), id).rowcount:
        abort(409, "This request has already been answered.")
    if status == "accepted" and r["listing_id"]:
        complete_sale(r["listing_id"], r["from_id"], r["quantity"])
    notify(r["from_id"], f"{g.user['name']} {status} your request", "/app/requests")
    db().commit()
    return redirect(url_for("requests_page"))


# --- project builder

@app.route("/app/projects", methods=["GET", "POST"])
@login_required
def projects():
    if request.method == "POST":
        description = text("description", 1000, True)
        plan = ai.project_plan(description)
        if plan.get("error") or not plan["items"]:
            plan = template_plan(description) or dict(name=description[:60], items=[], trades=[], source="manual")
        id = run("INSERT INTO projects(user_id,description,name,plan) VALUES(?,?,?,?)", g.user["id"], description, plan["name"][:80], json.dumps(plan)).lastrowid
        db().commit()
        return redirect(url_for("project", id=id))
    return render_template("projects.html", items=rows("SELECT * FROM projects WHERE user_id=? ORDER BY id DESC", g.user["id"]))


@app.route("/app/projects/<int:id>", methods=["GET", "POST"])
@login_required
def project(id):
    p = get_or_404("SELECT * FROM projects WHERE id=? AND user_id=?", id, g.user["id"])
    plan = json.loads(p["plan"])
    if request.method == "POST":
        if request.form.get("action") == "delete":
            run("DELETE FROM projects WHERE id=?", id)
            db().commit()
            flash("Project deleted.")
            return redirect(url_for("projects"))
        if request.form.get("action") in ("post_job", "close_job"):
            hiring = request.form["action"] == "post_job"
            trades = [t for t in TRADES if t in request.form.getlist("trades")] if hiring else plan["trades"]
            if hiring and not trades:
                abort(400, "Choose at least one trade.")
            run("UPDATE projects SET plan=? WHERE id=?", json.dumps({**plan, "trades": trades, "hiring": hiring}), id)
            if hiring and not plan.get("hiring"):
                for w in with_distance(rows(WORKERS), (g.user["lat"], g.user["lon"])):
                    if w["id"] != g.user["id"] and w["trade"] in trades and w["distance"] <= w["work_radius"]:
                        notify(w["id"], f"New job near you: {p['name']}", "/app/dashboard")
            db().commit()
            flash("Job posted. Workers who ask for it appear under Requests." if hiring else "Job closed. Workers no longer see it.")
            return redirect(url_for("project", id=id))
        f = request.form
        lines = zip(f.getlist("item_material"), f.getlist("item_quantity"), f.getlist("item_grade"), f.getlist("item_purpose"))
        items = [dict(material=m, quantity=int(q), min_grade=gr, purpose=why[:100]) for m, q, gr, why in lines
                 if m in MATERIALS and gr in dict(GRADES) and q.isdecimal() and 0 < int(q) <= 10**6]
        run("UPDATE projects SET plan=?, radius=? WHERE id=?", json.dumps({**plan, "items": items[:20]}), number("radius", 1, 3000), id)
        db().commit()
        return redirect(url_for("project", id=id))
    here = (g.user["lat"], g.user["lon"])
    live = with_distance(rows(LIVE + "AND l.seller_id!=?", g.user["id"]), here)
    result = []
    for need in plan["items"]:
        picks, short = match(need, live, p["radius"])
        # Two lines can need the same material, so pieces given to one are gone for the next.
        for pick in picks:
            next(l for l in live if l["id"] == pick["id"])["quantity"] -= pick["take"]
        result.append((need, picks, short))
    people = sorted((w for w in with_distance(rows(WORKERS), here) if w["trade"] in plan["trades"] and w["distance"] <= w["work_radius"]),
                    key=lambda w: w["distance"])
    return render_template("project.html", p=p, plan=plan, result=result, people=people,
                           total=sum(pick["cost"] for _, picks, _ in result for pick in picks))


# --- admin and verification

ALL_ASSESSMENTS = "SELECT a.*, u.name seller, u.city FROM assessments a JOIN users u ON u.id=a.user_id "


@app.get("/admin")
@login_required(roles=("admin",))
def admin():
    return render_template("admin.html", stats=platform_stats(),
        inspections=one("SELECT COUNT(*) n FROM assessments WHERE status='needs_inspection'")["n"],
        pending=one("SELECT COUNT(*) n FROM listings WHERE status='pending'")["n"])


@app.route("/admin/assessments", methods=["GET", "POST"])
@login_required(roles=("admin", "engineer"))
def admin_assessments():
    if request.method == "POST":
        a = get_or_404("SELECT * FROM assessments WHERE id=? AND status='reusable'", number("id", 1, 2**53))
        run("UPDATE assessments SET status='needs_inspection', reasons=? WHERE id=?", json.dumps([f"Sent to inspection by {g.user['name']}"]), a["id"])
        run("UPDATE listings SET status='withdrawn' WHERE assessment_id=? AND status IN('live','pending')", a["id"])
        log(a["id"], "Sent to inspection and taken off the marketplace")
        notify(a["user_id"], f"{a['title']} was sent to inspection", url_for("assessment", id=a["id"]))
        db().commit()
        return redirect(url_for("admin_assessments"))
    return render_template("admin_assessments.html", items=rows(ALL_ASSESSMENTS + "ORDER BY a.id DESC"))


@app.route("/admin/inspections", methods=["GET", "POST"])
@login_required(roles=("admin", "engineer"))
def admin_inspections():
    if request.method == "POST":
        a = get_or_404("SELECT * FROM assessments WHERE id=? AND status='needs_inspection'", number("id", 1, 2**53))
        if a["user_id"] == g.user["id"]:
            abort(403, "Someone else has to inspect your own material.")
        verdict, note = choice("verdict", ("reusable", "not_recommended")), text("note", 500, True)
        run("UPDATE assessments SET status=?, inspector_id=?, reasons='[]' WHERE id=?", verdict, g.user["id"], a["id"])
        log(a["id"], f"Inspected by {g.user['name']}: {STATUS[verdict].lower()}. {note}")
        notify(a["user_id"], f"Inspection finished for {a['title']}", url_for("assessment", id=a["id"]))
        db().commit()
        return redirect(url_for("admin_inspections"))
    items = rows(ALL_ASSESSMENTS + "WHERE a.status='needs_inspection' ORDER BY a.id")
    return render_template("admin_inspections.html", items=[{**a, "reasons": json.loads(a["reasons"]), "photos": photos(a["id"])} for a in items])


@app.route("/admin/listings", methods=["GET", "POST"])
@login_required(roles=("admin",))
def admin_listings():
    if request.method == "POST":
        l = get_or_404(LISTING + "WHERE l.id=? AND l.status IN('pending','live')", number("id", 1, 2**53))
        status = choice("action", ("live", "rejected"))
        run("UPDATE listings SET status=? WHERE id=?", status, l["id"])
        log(l["assessment_id"], "Approved for the marketplace" if status == "live" else "Listing rejected by an admin")
        notify(l["seller_id"], f"{l['title']} is {'live on the marketplace' if status == 'live' else 'not approved for the marketplace'}", "/app/my-listings")
        db().commit()
        return redirect(url_for("admin_listings"))
    return render_template("admin_listings.html", items=rows(LISTING + "ORDER BY l.status!='pending', l.id DESC"))


@app.route("/admin/users", methods=["GET", "POST"])
@login_required(roles=("admin",))
def admin_users():
    if request.method == "POST":
        id = number("id", 1, 2**53)
        if id == g.user["id"]:
            abort(400, "You cannot change your own access.")
        run("UPDATE users SET role=?, active=? WHERE id=?", choice("role", ("user", "engineer", "admin")), "active" in request.form, id)
        db().commit()
        flash("Access updated.")
        return redirect(url_for("admin_users"))
    return render_template("admin_users.html", items=rows("SELECT * FROM users ORDER BY id"))


@app.get("/admin/analytics")
@login_required(roles=("admin",))
def admin_analytics():
    return render_template("reports.html", stats=platform_stats(), platform=True)


sys.modules.setdefault("app", sys.modules[__name__])  # age.py and chat.py import this file by name, also when it is run as a script
import age  # noqa: E402
import chat  # noqa: E402, F401

if __name__ == "__main__":
    # HOST=0.0.0.0 lets phones on the same Wi-Fi open the site and scan QR codes.
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 5000)))
