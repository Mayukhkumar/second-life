"""Scoring, pricing, matching and date checks. No web or database code here."""
import re
from calendar import monthrange
from datetime import date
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
    "ceramics": dict(label="Ceramics", unit="piece", price=300, kg=12, life=50),
    "plastic": dict(label="Plastic", unit="piece", price=60, kg=2, life=30),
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


def same_material(a, b):
    """Tiles are a ceramic, and "other" cannot contradict anything."""
    return a == b or "other" in (a, b) or {a, b} == {"tiles", "ceramics"}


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
        elif not same_material(material, ai["material"]):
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


# --- age verification

KINDS = {"manufactured": "Manufacturing date", "installed": "Installation date", "recovered": "Recovery date"}
SOURCES = ["Marking on the material", "Mill or factory certificate", "Invoice or bill", "Building plan or permit", "Demolition record",
           "Laboratory report", "Photograph", "Owner's memory", "Other"]
EVENTS = {"stored": "Stored", "repaired": "Repaired", "moved": "Moved to another place", "owner_changed": "Changed owner", "sampled": "Sample taken for a lab",
          "other": "Other event"}
DISCLAIMERS = [
    "Second Life does not test materials. Laboratory findings come from the laboratory named in the report.",
    "Verified means an engineer or admin on Second Life checked the evidence. It is not a guarantee.",
    "An age does not show strength or safety. A qualified engineer must check any material before structural use.",
]

# shortcut: general guidance, have a qualified engineer check the wording before relying on it
DATING = {
    "dendrochronology": dict(name="Dendrochronology (tree rings)", materials=("wood",), destructive="Usually needs a small core or a clean cut end", lab=True,
        why="Wood keeps a pattern of yearly growth rings that can be matched to a dated regional record.",
        shows="The years the rings grew. The felling year only if the outer edge of the tree survives.",
        limits="Needs enough rings and a matching record for the species and region. It cannot show when the wood was installed."),
    "radiocarbon": dict(name="Radiocarbon dating", materials=("wood",), destructive="Destructive, a small sample is used up", lab=True,
        why="Wood contains carbon from the years it was growing.",
        shows="A date range for when the sampled wood grew, which can be well before the tree was cut.",
        limits="Ranges are often too wide to be useful for recent buildings. It cannot show when the wood was installed."),
    "thermoluminescence": dict(name="Thermoluminescence", materials=("bricks", "tiles", "ceramics"), destructive="Destructive, a sample is removed", lab=True,
        why="Fired clay stores a signal that starts again from zero when it is fired.",
        shows="Roughly when the clay was last fired, which is usually when it was made.",
        limits="Gives a range, and a later fire can reset the signal. It cannot show when the piece was installed."),
    "maker_records": dict(name="Maker's marks and production records", materials=("bricks", "tiles", "ceramics", "glass", "plastic"), destructive="Non-destructive", lab=False,
        why="Many makers stamp, print or mould a name, code or date on their products.",
        shows="The likely production period, if the mark can be matched to the maker's records.",
        limits="Many pieces have no mark, and marks can be reused or copied. On plastic, a date may belong to the mould."),
    "construction_documents": dict(name="Construction documents", materials=("concrete",), destructive="Non-destructive", lab=False,
        why="Concrete is usually cast or placed during a recorded stage of building work.",
        shows="The likely casting or installation period of the part of the building the papers describe.",
        limits="The papers must clearly cover this part of the building. Later repairs may be missing."),
    "concrete_analysis": dict(name="Petrographic or chemical analysis", materials=("concrete",), destructive="Destructive, usually a drilled core", lab=True,
        why="A specialist can study the cement, the stone and how the concrete has aged.",
        shows="Composition and condition, and sometimes a broad period.",
        limits="It rarely gives a date by itself and should be read together with building records."),
    "mill_certificate": dict(name="Mill certificate and steel markings", materials=("steel",), destructive="Non-destructive", lab=False,
        why="Steel is often sold with a certificate that names its production batch.",
        shows="Maker, grade, production batch and often the production date.",
        limits="The batch number must match a marking on the steel itself. It cannot show when the steel was installed."),
    "polymer_analysis": dict(name="Polymer analysis", materials=("plastic",), destructive="Usually needs a small sample", lab=True,
        why="A laboratory can identify the type of plastic and how far it has aged.",
        shows="The type of plastic and its condition. The type can rule out dates before that plastic was sold.",
        limits="Ageing depends on sun and heat, so it does not give a production date."),
}


def dating_methods(material):
    return [k for k, m in DATING.items() if material in m["materials"]]


def span(value):
    """First and last day a date can mean: "2004" is the whole year. None when it is not a date."""
    found = re.fullmatch(r"(\d{4})(?:-(\d\d)(?:-(\d\d))?)?", value or "")
    if not found:
        return None
    y, m, d = (int(p) if p else None for p in found.groups())
    try:
        return (date(y, m, d), date(y, m, d)) if d else (date(y, m, 1), date(y, m, monthrange(y, m)[1])) if m else (date(y, 1, 1), date(y, 12, 31))
    except ValueError:
        return None


def between(earliest, latest):
    """span() for a range. An open end uses the other end."""
    a, b = span(earliest or latest), span(latest or earliest)
    return (a[0], b[1]) if a and b else None


def show_date(value):
    day = span(value)
    return value or "" if not day else {4: str(day[0].year), 7: f"{day[0]:%b %Y}"}.get(len(value), f"{day[0].day} {day[0]:%b %Y}")


def show_range(earliest, latest):
    return show_date(earliest) if earliest == latest else f"{show_date(earliest)} to {show_date(latest)}"


def years_old(earliest, latest, today):
    first, last = between(earliest, latest)
    whole = lambda d: max(0, today.year - d.year - ((today.month, today.day) < (d.month, d.day)))  # noqa: E731
    low, high = whole(last), whole(first)
    return "Under 1 year" if not high else f"About {high} year{'s' if high != 1 else ''}" if low == high else f"About {low} to {high} years"


BANDS = {"new": (0, 5), "mid": (5, 15), "old": (15, 30), "aged": (30, 2000)}


def batch_code(id):
    return f"SL-{id:06d}"


def check_dates(batch, dates, reports, today):
    """Fixed rules for clear contradictions. Never changes a date and never judges the person who gave it.

    batch: id, material, made_year, age (questionnaire band), assessed (ISO date). dates: kind -> record. reports: lab_reports rows.
    Returns findings as dicts. "involved" names the exact values, so a changed date counts as a new finding.
    """
    found = []

    def add(code, title, involved, explanation, possible, action, report_id=None):
        found.append(dict(code=code, title=title, involved=involved, explanation=explanation, possible=possible, action=action, report_id=report_id))

    known = {k: between(r["earliest"], r["latest"]) for k, r in dates.items() if r and r["state"] == "known"}
    shown = {k: f"{KINDS[k]}: {show_range(dates[k]['earliest'], dates[k]['latest'])}" for k in known}
    verb = {"manufactured": "made", "installed": "installed", "recovered": "recovered"}
    for first, second in (("manufactured", "installed"), ("installed", "recovered"), ("manufactured", "recovered")):
        if first in known and second in known and known[second][1] < known[first][0]:
            add(f"order_{first}_{second}", f"{verb[second].capitalize()} before it was {verb[first]}", f"{shown[first]}. {shown[second]}.",
                f"Material cannot be {verb[second]} before it is {verb[first]}.",
                ["A typing mistake", "The two dates were swapped", "The dates describe different pieces"], "Check both dates against their documents and submit the correct one.")

    missing = [KINDS[k].lower() for k in KINDS if not dates.get(k) or dates[k]["state"] == "unknown"]
    if missing:
        add("missing", "Some lifecycle dates are missing", f"Missing: {', '.join(missing)}.", "The history of this batch has gaps, so its age is less certain.",
            ["The records were lost", "The date was never recorded"], "Look for invoices, plans or demolition records, or leave the date as unknown.")

    if "manufactured" in known:
        made = known["manufactured"]
        if batch["made_year"] and not made[0].year <= batch["made_year"] <= made[1].year:
            add("made_year", "Manufacturing dates do not agree", f"{shown['manufactured']}. Year given when the batch was added: {batch['made_year']}.",
                "The manufacturing date differs from the year the seller gave first.", ["The first answer was a guess", "A better record was found later"],
                "Confirm which one the evidence supports.")
        if batch["age"] in BANDS:
            low, high = BANDS[batch["age"]]
            assessed = span(batch["assessed"])[0]
            youngest, oldest = (assessed - made[1]).days / 365.25, (assessed - made[0]).days / 365.25
            if oldest < low - 1 or youngest > high + 1:
                add("age_band", "The age does not match the seller's first answer", f"{shown['manufactured']}. First answer: {QUESTIONS[0][3][batch['age']][0].lower()}.",
                    "The age worked out from the manufacturing date is outside the age range chosen when the batch was added.",
                    ["The first answer was a guess", "The first answer was about the building, not the material"], "Confirm the manufacturing date. The score used the first answer.")

    for r in reports:
        name = f"Lab report {r['reference'] or r['id']}"
        day = span(r["report_date"])
        if day and day[0] > today:
            add(f"report_future_{r['id']}", "Lab report has a future date", f"{name}, dated {show_date(r['report_date'])}.", "A finished report cannot be dated in the future.",
                ["A typing mistake", "Day and month were swapped"], "Compare the date with the document.", r["id"])
        elif day and "recovered" in known and day[1] < known["recovered"][0]:
            add(f"report_early_{r['id']}", "Lab report is older than the recovery", f"{name}, dated {show_date(r['report_date'])}. {shown['recovered']}.",
                "The report was written before the material was taken out of the building.",
                ["The sample was taken while the material was still in place", "The report is about another sample"], "Ask the laboratory when and where the sample was taken.", r["id"])
        codes = {int(n) for n in re.findall(r"SL-?0*(\d+)", r["sample_id"], re.I)}
        if batch["id"] not in codes:
            add(f"report_sample_{r['id']}", "Lab report may be about another sample", f"{name}, sample {r['sample_id'] or 'not given'}. This batch is {batch_code(batch['id'])}.",
                "The sample names a different batch." if codes else "The sample ID does not include this batch's ID, so the link cannot be confirmed from the report alone.",
                ["The laboratory used its own numbering", "The wrong report was uploaded"], "Ask the laboratory or the uploader for proof that links the sample to this batch.", r["id"])
        if r["material"] and not same_material(r["material"], batch["material"]):
            add(f"report_material_{r['id']}", "Lab report names a different material", f"{name}: {MATERIALS[r['material']]['label']}. This batch: {MATERIALS[batch['material']]['label']}.",
                "The report describes a material that does not match this batch.", ["The wrong report was uploaded", "The batch was added under the wrong material"],
                "Check the report and the material of the batch.", r["id"])
        lab = between(r["dated_from"], r["dated_to"])
        if lab and "manufactured" in known and (lab[1] < known["manufactured"][0] or lab[0] > known["manufactured"][1]):
            add(f"report_age_{r['id']}", "Lab result and manufacturing date do not agree",
                f"{name}: {show_range(r['dated_from'] or r['dated_to'], r['dated_to'] or r['dated_from'])}. {shown['manufactured']}.",
                "The date range in the report does not overlap the manufacturing date.",
                ["The method measured something else, such as tree growth or a later fire", "The manufacturing date was a guess"],
                "Ask the laboratory what its range describes, then review the manufacturing date.", r["id"])
    dated = [(r, between(r["dated_from"], r["dated_to"])) for r in reports if between(r["dated_from"], r["dated_to"])]
    for i, (a, x) in enumerate(dated):
        for b, y in dated[i + 1:]:
            if x[1] < y[0] or y[1] < x[0]:
                add(f"reports_{a['id']}_{b['id']}", "Two lab reports do not agree", f"Lab report {a['reference'] or a['id']} and lab report {b['reference'] or b['id']}.",
                    "Their date ranges do not overlap.", ["They tested different pieces", "They used different methods"], "Compare the samples and methods of both reports.", b["id"])
    return found
