"""Scoring, pricing and matching. No web or database code here."""
from math import asin, cos, radians, sin, sqrt
from statistics import median

# price: guide price in rupees for one good reclaimed unit. kg: typical weight of one unit. life: years.
# shortcut: hand-set guide figures, replace with local market data once there are real sales
MATERIALS = {
    "bricks": dict(label="Bricks", unit="brick", price=6, kg=3, life=100),
    "steel": dict(label="Steel / Iron", unit="rod", price=350, kg=10, life=60),
    "wood": dict(label="Wood", unit="piece", price=160, kg=8, life=45),
    "concrete": dict(label="Concrete", unit="block", price=35, kg=18, life=60),
    "glass": dict(label="Glass", unit="panel", price=450, kg=15, life=50),
    "tiles": dict(label="Tiles", unit="tile", price=25, kg=2, life=50),
    "other": dict(label="Other", unit="item", price=100, kg=5, life=40),
}

# Each option: value -> (label, fraction of the question's points). Age is scored against material life.
QUESTIONS = [
    ("age", "How old is this material?", 10, {
        "new": ("Under 5 years", 3), "mid": ("5 to 15 years", 10), "old": ("15 to 30 years", 22),
        "aged": ("Over 30 years", 40), "unknown": ("Not sure", 30)}),
    ("connection", "How is it attached?", 10, {
        "loose": ("Not attached / leftover", 1), "bolted": ("Bolted or screwed", .9), "nailed": ("Nailed", .65),
        "mortar": ("Set in mortar", .55), "welded": ("Welded or glued", .3)}),
    ("dismantling", "How will it be removed?", 12, {
        "hand": ("By hand, piece by piece", 1), "tools": ("With power tools", .75),
        "machine": ("By machine, carefully", .5), "demolition": ("Full demolition", .2)}),
    ("condition", "What condition is it in?", 50, {}),
    ("handling", "How will it be handled?", 10, {
        "covered": ("Stacked and covered", 1), "stacked": ("Stacked outdoors", .7),
        "pile": ("Loose pile", .35), "unknown": ("Not decided", .4)}),
    ("maintenance", "Has it been repaired or maintained?", 8, {
        "maintained": ("Maintained regularly", 1), "repaired": ("Repaired before", .7),
        "never": ("Never maintained", .5), "unknown": ("Not sure", .4)}),
]
INDICATORS = {
    "cracks": ("No visible cracks", 25), "edges": ("No broken edges", 25), "water": ("No visible water damage", 20),
    "dimensions": ("Suitable dimensions", 15), "usage": ("Previous usage disclosed", 15),
}
GRADES = [("A", 80), ("B", 65), ("C", 45), ("D", 0)]

CITIES = {
    "Ahmedabad": (23.02, 72.57), "Bengaluru": (12.97, 77.59), "Bhopal": (23.26, 77.41), "Bhubaneswar": (20.30, 85.82),
    "Chandigarh": (30.73, 76.78), "Chennai": (13.08, 80.27), "Coimbatore": (11.02, 76.96), "Dehradun": (30.32, 78.03),
    "Delhi": (28.61, 77.21), "Durgapur": (23.52, 87.31), "Gurugram": (28.46, 77.03), "Guwahati": (26.14, 91.74),
    "Hyderabad": (17.39, 78.49), "Indore": (22.72, 75.86), "Jaipur": (26.91, 75.79), "Kochi": (9.93, 76.27),
    "Kolkata": (22.57, 88.36), "Lucknow": (26.85, 80.95), "Mangaluru": (12.91, 74.86), "Mumbai": (19.08, 72.88),
    "Mysuru": (12.30, 76.64), "Nagpur": (21.15, 79.09), "Noida": (28.54, 77.39), "Patna": (25.59, 85.14),
    "Pune": (18.52, 73.86), "Raipur": (21.25, 81.63), "Ranchi": (23.34, 85.31), "Siliguri": (26.73, 88.40),
    "Surat": (21.17, 72.83), "Thiruvananthapuram": (8.52, 76.94), "Visakhapatnam": (17.69, 83.22),
}
TRADES = ["Carpenter", "Mason", "Plumber", "Electrician", "Welder", "Painter", "Labourer", "Dismantling crew"]


def grade(score):
    return next(g for g, floor in GRADES if score >= floor)


def score_answers(material, answers):
    """Return [(label, points, max)] for every question. answers['condition'] is a list of indicator keys."""
    rows = []
    for key, label, weight, options in QUESTIONS:
        if key == "condition":
            got = sum(INDICATORS[i][1] for i in answers["condition"]) / 100
        elif key == "age":
            got = max(.2, 1 - options[answers["age"]][1] / MATERIALS[material]["life"])
        else:
            got = options[answers[key]][1]
        rows.append((label, round(weight * got), weight))
    return rows


def assess(material, answers, ai=None):
    """Combine the questionnaire with the photo report. Returns (score, status, reasons)."""
    score = sum(points for _, points, _ in score_answers(material, answers))
    reasons = []
    if "cracks" not in answers["condition"]:
        reasons.append("Cracks may be present")
    if "water" not in answers["condition"]:
        reasons.append("Water damage may be present")
    if ai and not ai.get("error"):
        score = round(.7 * score + .3 * ai["condition_score"])
        if ai["severe_damage"]:
            reasons.append("The photos show serious damage")
        if not ai["shows_material"]:
            reasons.append("The photos do not clearly show the material")
        elif "other" not in (material, ai["material"]) and ai["material"] != material:
            reasons.append(f"The photos look like {MATERIALS[ai['material']]['label'].lower()}, not {MATERIALS[material]['label'].lower()}")
    if score < 40:
        return score, "not_recommended", reasons + ["The overall score is below 40"]
    if score < 65:
        reasons.append("The overall score is below 65")
    return score, "needs_inspection" if reasons else "reusable", reasons


def price_range(material, score, sold_prices=()):
    """Guide price for one unit, blended with comparable listings once there are at least three."""
    guide = MATERIALS[material]["price"] * (.4 + .6 * score / 100)
    if len(sold_prices) >= 3:
        guide = (guide + median(sold_prices)) / 2
    return max(1, round(guide * .85)), max(1, round(guide * 1.15))


def haul_radius(material, quantity, unit_price):
    """Distance at which a round of transport costs about a quarter of what the batch is worth."""
    tonnes = max(1, quantity * MATERIALS[material]["kg"] / 1000)
    return int(min(200, max(5, .25 * quantity * unit_price / (25 * tonnes))))


def km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(radians, (lat1, lon1, lat2, lon2))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 12742 * asin(sqrt(h))


def match(need, listings, radius):
    """Choose batches for one bill-of-materials line, weighing quality, price and distance.

    listings: dicts with material, score, price, quantity, distance. Returns (picks, shortfall).
    """
    floor = dict(GRADES)[need["min_grade"]]
    pool = [l for l in listings if l["material"] == need["material"] and l["score"] >= floor
            and l["distance"] <= radius and l["quantity"] > 0]
    cheapest = min((l["price"] for l in pool), default=0)
    for l in pool:
        value = cheapest / l["price"] if l["price"] else 1
        l["fit"] = .4 * l["score"] / 100 + .35 * value + .25 * (1 - l["distance"] / radius)
    picks, left = [], need["quantity"]
    for l in sorted(pool, key=lambda l: -l["fit"]):
        if not left:
            break
        take = min(left, l["quantity"])
        picks.append({**l, "take": take, "cost": take * l["price"]})
        left -= take
    return picks, left


# Used when no Claude credentials are set up.
PLANS = {
    ("treehouse", "tree house"): ("Treehouse", [("wood", 50, "B", "Deck, walls and railing"), ("steel", 8, "B", "Support brackets")], ["Carpenter", "Welder"]),
    ("doghouse", "dog house", "kennel"): ("Dog house", [("wood", 18, "C", "Walls, floor and roof"), ("tiles", 24, "C", "Roof covering")], ["Carpenter"]),
    ("greenhouse", "green house"): ("Greenhouse", [("wood", 30, "B", "Frame"), ("glass", 16, "B", "Walls and roof"), ("bricks", 80, "C", "Base course")], ["Carpenter", "Mason"]),
    ("shed",): ("Garden shed", [("wood", 60, "B", "Frame and cladding"), ("bricks", 100, "C", "Base"), ("glass", 2, "B", "Windows")], ["Carpenter", "Mason"]),
    ("furniture", "bench", "table", "chair"): ("Outdoor furniture", [("wood", 16, "B", "Seats, tops and legs"), ("steel", 4, "C", "Bracing")], ["Carpenter"]),
    ("wall", "boundary"): ("Boundary wall", [("bricks", 500, "B", "Wall"), ("steel", 6, "B", "Reinforcement")], ["Mason"]),
}


def template_plan(description):
    text = description.lower()
    for words, (name, items, trades) in PLANS.items():
        if any(w in text for w in words):
            return dict(name=name, trades=trades, source="template",
                        items=[dict(material=m, quantity=q, min_grade=g, purpose=p) for m, q, g, p in items])
