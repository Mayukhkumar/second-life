"""The downloadable material passport. Gets data that is already safe to share, see age_view(public=True)."""
from datetime import date
from pathlib import Path

from fpdf import FPDF

from logic import KINDS, MATERIALS, show_date, show_range

FONTS = Path(__file__).resolve().parent / "fonts"  # shortcut: no Hindi or Kannada letters, add a Noto font when titles use them
BLUE, GREY, TEXT, LINE = (27, 98, 216), (99, 107, 118), (61, 67, 75), (223, 227, 233)
FILL = {"verified": (221, 243, 228), "accepted": (221, 243, 228), "estimated": (255, 237, 204), "unknown": (243, 245, 248)}
INK = {"verified": (15, 92, 43), "accepted": (15, 92, 43), "estimated": (125, 67, 0), "unknown": TEXT}


class Passport(FPDF):
    def __init__(self, code):
        super().__init__(format="A4")
        self.code = code
        self.add_font("body", "", FONTS / "DejaVuSans.ttf")
        self.add_font("body", "B", FONTS / "DejaVuSans-Bold.ttf")
        self.set_margins(18, 18)
        self.set_auto_page_break(True, 20)
        self.set_title(f"Material passport {code}")
        self.set_author("Second Life")
        self.add_page()

    def footer(self):
        self.set_y(-14)
        self.set_font("body", "", 7.5)
        self.set_text_color(*GREY)
        self.cell(0, 5, f"Second Life material passport {self.code}, made {show_date(date.today().isoformat())}. Page {self.page_no()} of {{nb}}")

    def room(self, height):
        if self.will_page_break(height):
            self.add_page()

    def say(self, text, size=9.5, style="", color=TEXT, gap=1.5):
        self.set_font("body", style, size)
        self.set_text_color(*color)
        self.multi_cell(0, size * .52, text, align="L", new_x="LMARGIN", new_y="NEXT")
        self.ln(gap)

    def heading(self, text):
        self.room(28)
        self.ln(3)
        self.say(text, 13, "B", BLUE, 2)

    def row(self, label, value, status=None):
        """One line of a two-column list, with an optional status label on the right."""
        self.set_font("body", "", 9.5)
        width = self.epw - 54 - (34 if status else 0)
        height = 5 * max(1, len(self.multi_cell(width, 5, str(value), dry_run=True, output="LINES", align="L"))) + 3
        self.room(height)
        y = self.get_y() + 1.5
        self.set_text_color(*GREY)
        self.set_xy(self.l_margin, y)
        self.cell(54, 5, label)
        self.set_text_color(*TEXT)
        self.multi_cell(width, 5, str(value), align="L")
        if status:
            self.set_xy(self.w - self.r_margin - 30, y)
            self.set_fill_color(*FILL[status])
            self.set_text_color(*INK[status])
            self.set_font("body", "B", 8)
            self.cell(30, 5, status.upper(), align="C", fill=True)
        self.set_draw_color(*LINE)
        self.line(self.l_margin, y + height - 1.5, self.w - self.r_margin, y + height - 1.5)
        self.set_xy(self.l_margin, y + height - 1.5)

    def item(self, title, text):
        self.room(26)
        self.say(title, 9.5, "B", gap=.5)
        self.say(text, 8.5, gap=2.5)


def build(v, owner, events, pictures, qr, link):
    a, pdf = v["a"], Passport(v["code"])
    material = MATERIALS[a["material"]]
    pdf.set_fill_color(*BLUE)
    pdf.rect(0, 0, pdf.w, 6, "F")
    top = pdf.get_y()
    pdf.image(qr, x=pdf.w - pdf.r_margin - 34, y=top, w=34, alt_text="QR code for this passport", link=link)
    pdf.set_right_margin(58)
    pdf.say("SECOND LIFE MATERIAL PASSPORT", 8.5, "B", GREY)
    pdf.say(a["title"], 18, "B", gap=1)
    pdf.say(f"Batch {v['code']}\nScan the code to see the latest version.", 9, "", GREY)
    pdf.set_right_margin(18)
    pdf.set_y(max(pdf.get_y(), top + 37))

    pdf.heading("Material")
    pdf.row("Passport and batch ID", v["code"])
    pdf.row("Material", material["label"])
    pdf.row("Batch size", f"{a['quantity']:,} {material['unit']}{'s' if a['quantity'] != 1 else ''}")
    pdf.row("Original source", a["source"] or "Not given")
    pdf.row("Previous use", a["previous_use"] or "Not given")
    pdf.row("Current owner", owner)
    pdf.row("Condition score", f"{a['score']} out of 100")
    if pictures:
        pdf.ln(4)
        pdf.room(38)
        y = pdf.get_y()
        for i, p in enumerate(pictures):
            pdf.image(p, x=pdf.l_margin + i * 59, y=y, w=56, h=36, keep_aspect_ratio=True, alt_text=f"Photo {i + 1} of the batch")
        pdf.set_y(y + 37)

    pdf.heading("Age verification")
    for kind, label in KINDS.items():
        r = v["dates"][kind]
        pdf.row(label, r["shown"] if r else "Not given", r["status"] if r else "unknown")
    pdf.row("Laboratory assessment", show_date(v["assessed"]) or "No accepted report", "accepted" if v["assessed"] else "unknown")
    pdf.row("Estimated age", v["age"], v["age_status"])
    pdf.ln(2)
    pdf.say("Verified: a reviewer checked evidence that supports it. Estimated: based on a documented estimate or dating analysis. Unknown: not enough evidence.", 8, "", GREY)

    given = [(KINDS[k], r) for k, r in v["dates"].items() if r and r["source"]]
    if given:
        pdf.heading("Evidence")
        for label, r in given:
            parts = [r["source"], f"document no. {r['evidence_id']}" if r["evidence_id"] else "no document"]
            if r["reviewer_id"]:
                parts += [r["method"].lower(), r["uncertainty"] and f"uncertainty: {r['uncertainty']}", f"reviewed by an {r['reviewer_role']} on {show_date(r['reviewed'][:10])}"]
            else:
                parts.append("not reviewed yet")
            pdf.row(label, "; ".join(p for p in parts if p))

    pdf.heading("Laboratory reports")
    for r in v["reports"]:
        pdf.row("Laboratory", r["lab"])
        pdf.row("Report and sample", f"{r['reference']}, sample {r['sample_id']}")
        pdf.row("Method and date", f"{r['method']}, {show_date(r['report_date'])}")
        if r["dated_from"] or r["dated_to"]:
            pdf.row("Range given by the lab", show_range(r["dated_from"] or r["dated_to"], r["dated_to"] or r["dated_from"]))
        pdf.row("Findings", r["findings"])
        pdf.ln(3)
    if not v["reports"]:
        pdf.say("No laboratory report has been accepted for this batch.")
    if v["waiting"]:
        pdf.say(f"{v['waiting']} uploaded report{'s are' if v['waiting'] != 1 else ' is'} waiting for review and not shown.")

    pdf.heading("Suggested dating methods")
    for m in v["methods"]:
        pdf.item(m["name"], f"{m['why']} Can show: {m['shows']} {m['destructive']}. "
                            f"{'Needs a specialist laboratory.' if m['lab'] else 'Does not need a specialist laboratory.'} {m['limits']}")
    if not v["methods"]:
        pdf.say("No method can be suggested for this material without a specialist.")

    pdf.heading("Discrepancies")
    for f in v["findings"]:
        pdf.item(f"{f['title']} ({f['status']})", f"{f['involved']} {f['explanation']} " + (f"Reviewer: {f['resolution']}" if f["resolution"] else f"Next step: {f['action']}"))
    if not v["findings"]:
        pdf.say("No discrepancies are recorded. This does not prove that the dates are correct.")

    pdf.heading("Verification history")
    for t in v["trail"]:
        pdf.row(show_date(t["created"][:10]), f"{t['action']} by an {t['role']}. {t['detail']} {t['reason']}")
    if not v["trail"]:
        pdf.say("Nothing has been reviewed yet.")
    pdf.heading("Passport history")
    for e in events:
        pdf.row(show_date(e["created"][:10]), e["text"])
    pdf.heading("Limits of this passport")
    for d in v["disclaimers"]:
        pdf.say(d, 8.5)
    return bytes(pdf.output())
