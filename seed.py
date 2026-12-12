"""Fill an empty database with demo people and materials: python seed.py

Every demo account, the admin included, gets the same random password. It is printed once at the end.
"""
import json
import secrets

from werkzeug.security import generate_password_hash

from app import DATA, app, db, log, one, run, save_assessment
from logic import CITIES, template_plan

PASSWORD = secrets.token_urlsafe(12)

# name, email, role, kind, city, km-ish offset in degrees, trade, rate, work radius
PEOPLE = [
    ("Demo Admin", "admin@demo.test", "admin", "individual", "Bengaluru", (0, 0)),
    ("Demo Engineer", "engineer@demo.test", "engineer", "individual", "Bengaluru", (0, 0)),
    ("Demo Buyer", "buyer@demo.test", "user", "individual", "Bengaluru", (0, 0)),
    ("Demo Seller", "seller@demo.test", "user", "company", "Bengaluru", (.03, .02)),
    ("Northside Demolition", "northside@demo.test", "user", "company", "Bengaluru", (.09, .01)),
    ("Lakeview Renovations", "lakeview@demo.test", "user", "company", "Bengaluru", (-.06, .05)),
    ("Palace Road Salvage", "palace@demo.test", "user", "company", "Mysuru", (0, 0)),
    ("Demo Carpenter", "carpenter@demo.test", "user", "worker", "Bengaluru", (.02, -.03), "Carpenter", 1200, 30),
    ("Demo Mason", "mason@demo.test", "user", "worker", "Bengaluru", (-.04, 0), "Mason", 1000, 25),
    ("Demo Plumber", "plumber@demo.test", "user", "worker", "Bengaluru", (.05, .05), "Plumber", 1100, 20),
    ("Demo Welder", "welder@demo.test", "user", "worker", "Mysuru", (0, 0), "Welder", 1300, 150),
]
ALL = ["cracks", "edges", "water", "dimensions", "usage"]


def answers(age, connection, dismantling, condition, handling="covered", maintenance="maintained"):
    return dict(age=age, connection=connection, dismantling=dismantling, condition=condition, handling=handling, maintenance=maintenance)


# seller, material, answers, title, pieces, source, previous use, year, price (None: not listed), description
BATCHES = [
    ("seller", "bricks", answers("aged", "mortar", "hand", ALL), "Red clay bricks, cleaned", 200, "1970s bungalow", "Garden wall", 1974, 6, "Mortar cleaned off by hand. Stacked on a pallet, ready for pick-up."),
    ("seller", "wood", answers("old", "bolted", "hand", ALL), "Teak planks, 6 ft", 30, "Office interior", "Wall panelling", 2004, 150, "Straight and dry. A few old screw holes."),
    ("northside", "wood", answers("mid", "nailed", "tools", ["cracks", "water", "dimensions", "usage"], "stacked"), "Pine planks, mixed lengths", 45, "Warehouse floor", "Flooring", 2014, 110, "Between 4 and 7 ft. Some worn edges."),
    ("lakeview", "wood", answers("old", "bolted", "hand", ALL), "Wooden doors with frames", 15, "Apartment block", "Bedroom doors", 2001, 900, "Standard 7 ft doors with hinges."),
    ("lakeview", "glass", answers("mid", "bolted", "hand", ALL), "Clear glass panels, 3 x 4 ft", 30, "Shop front", "Partition walls", 2016, 420, "Wrapped and stored upright."),
    ("northside", "steel", answers("mid", "loose", "tools", ALL, "stacked"), "Steel rods, 12 mm", 50, "Unused site stock", "Never installed", 2019, 330, "Light surface rust only. 3 m lengths."),
    ("seller", "tiles", answers("new", "loose", "hand", ALL), "Terracotta roof tiles", 320, "Leftover from a new roof", "Never used", 2024, 22, "Same batch, full boxes."),
    ("palace", "bricks", answers("aged", "mortar", "hand", ["cracks", "water", "dimensions", "usage"], "stacked"), "Old palace-road bricks", 900, "Demolished shop row", "Load-bearing wall", 1961, 5, "Larger than modern bricks. Good for garden work."),
    ("northside", "concrete", answers("mid", "mortar", "tools", ["cracks", "water", "dimensions", "usage"], "stacked"), "Solid concrete blocks", 140, "Compound wall", "Boundary wall", 2013, 30, "Some chipped corners."),
    ("lakeview", "wood", answers("old", "nailed", "tools", ["edges", "dimensions"], "pile", "never"), "Roof beams with stains", 12, "Old roof", "Roof structure", 1998, None, ""),
    ("northside", "concrete", answers("aged", "welded", "demolition", [], "pile", "never"), "Broken slab pieces", 60, "Car park", "Floor slab", 1985, None, ""),
]


# owner, description, trades. The name and material list come from the standard plans when one fits.
JOBS = [
    ("buyer", "Treehouse for two children in a mango tree, about 6 x 6 ft", ["Carpenter"]),
    ("buyer", "Garden shed with brick walls and a tiled roof", ["Mason", "Carpenter", "Labourer"]),
    ("lakeview", "Take down an old apartment interior and save the doors, pipes and wiring", ["Dismantling crew", "Plumber", "Electrician", "Labourer"]),
    ("northside", "Steel gate and railing from reused rods, then painted", ["Welder", "Painter"]),
]


def add_jobs():
    for who, description, trades in JOBS:
        plan = template_plan(description) or dict(name=description.split(",")[0][:60], items=[], source="manual")
        run("INSERT INTO projects(user_id,description,name,plan) SELECT id,?,?,? FROM users WHERE email=?",
            description, plan["name"], json.dumps({**plan, "trades": trades, "hiring": True}), f"{who}@demo.test")


def seed():
    if one("SELECT 1 FROM users"):
        raise SystemExit(f"The database in {DATA} already has data. Nothing was changed.")
    pw = generate_password_hash(PASSWORD)
    for name, email, role, kind, city, (dlat, dlon), *work in PEOPLE:
        lat, lon = CITIES[city]
        run("INSERT INTO users(name,email,pw_hash,role,kind,phone,city,lat,lon,trade,rate,work_radius) VALUES(?,?,?,?,?,'',?,?,?,?,?,?)",
            name, email, pw, role, kind, city, lat + dlat, lon + dlon, *(work or (None, None, None)))
    for who, material, given, title, pieces, source, use, year, price, description in BATCHES:
        user = one("SELECT * FROM users WHERE email=?", f"{who}@demo.test")
        id = save_assessment(user, material, given, title, pieces, source, use, year)
        status = one("SELECT status FROM assessments WHERE id=?", id)["status"]
        if price is not None:
            assert status == "reusable", f"{title} came out as {status}"
            run("INSERT INTO listings(assessment_id,seller_id,description,price,quantity,status) VALUES(?,?,?,?,?,'live')", id, user["id"], description, price, pieces)
            log(id, "Approved for the marketplace")
    add_jobs()
    db().commit()


if __name__ == "__main__":
    with app.app_context():
        seed()
    print(f"Demo data added. Sign in as admin@demo.test, or any other account in seed.py, with the password {PASSWORD}\nSave it now: it is not stored anywhere.")
