"""Age verification tests, with made-up documents. Run everything with: python -m unittest"""
import io
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import test_app  # sets up the temporary database, import it first
import age
import passport_pdf
from app import app, one, rows, run
from logic import DATING, MATERIALS, check_dates, dating_methods, span, years_old

PDF = b"%PDF-1.4\n% demonstration file, not a real report\n%%EOF\n"
REPORT = dict(lab="Demo Lab", reference="R-1", method="Thermoluminescence", report_date="2020-05", findings="DEMO DATA: fired between 1990 and 2000.",
              dated_from="1990", dated_to="2000", material="bricks")


def pdf(data=PDF):
    return io.BytesIO(data), "report.pdf"


class Rules(unittest.TestCase):
    def codes(self, reports=(), made_year=None, **dates):
        dates = {k: dict(state="known", earliest=v, latest=v) for k, v in dates.items()}
        batch = dict(id=7, material="bricks", made_year=made_year, age="aged", assessed="2026-01-01")
        return {f["code"] for f in check_dates(batch, dates, reports, date(2026, 6, 1))}

    def test_dates_are_compared_only_as_exactly_as_they_were_given(self):
        self.assertEqual(span("2004-02"), (date(2004, 2, 1), date(2004, 2, 29)))
        self.assertIsNone(span("2004-13"))
        self.assertIn("order_manufactured_installed", self.codes(manufactured="1990", installed="1985-06", recovered="2020"))
        self.assertEqual(self.codes(manufactured="1985", installed="1985-06", recovered="2020"), set())  # same year, no contradiction
        self.assertIn("order_manufactured_recovered", self.codes(manufactured="1990", recovered="1980"))
        self.assertIn("missing", self.codes(manufactured="1990"))
        self.assertIn("made_year", self.codes(made_year=1970, manufactured="1990"))
        self.assertIn("age_band", self.codes(manufactured="2020"))
        self.assertEqual(years_old("2000", "2005-12-31", date(2026, 6, 1)), "About 20 to 26 years")

    def test_reports_are_matched_to_the_batch(self):
        good = dict(id=1, reference="R", sample_id="SL-000007-A", material="bricks", report_date="2021", dated_from="1980", dated_to="1995")
        dates = dict(manufactured="1990", installed="1991", recovered="2020")
        self.assertEqual(self.codes([good], **dates), set())
        for change, code in ((dict(sample_id="SL-000008"), "report_sample_1"), (dict(sample_id=""), "report_sample_1"), (dict(material="wood"), "report_material_1"),
                             (dict(report_date="2019"), "report_early_1"), (dict(report_date="2030"), "report_future_1"), (dict(dated_from="2001", dated_to="2003"), "report_age_1")):
            self.assertEqual(self.codes([{**good, **change}], **dates), {code}, change)
        self.assertIn("reports_1_2", self.codes([good, {**good, "id": 2, "dated_from": "1950", "dated_to": "1960"}], **dates))

    def test_every_material_has_complete_advice(self):
        for material in MATERIALS:
            self.assertEqual(bool(dating_methods(material)), material != "other", material)
        for m in DATING.values():
            self.assertTrue(all(m[k] for k in ("name", "why", "shows", "limits", "destructive")))
            self.assertIn("lab", m)


class Passports(test_app.Site):
    """Uses the demo site from test_app. Only the tests below run here."""

    def setUp(self):
        super().setUp()
        self.seller, self.engineer, self.guest = self.login("seller"), self.login("engineer"), app.test_client()
        self.id = self.new_batch(self.seller)
        self.url, self.code = f"/app/assessments/{self.id}/age", f"SL-{self.id:06d}"
        self.token = self.db("SELECT token FROM assessments WHERE id=?", self.id)["token"]

    def all(self, sql, *args):
        with app.app_context():
            return rows(sql, *args)

    def add(self, kind, earliest="", who=None, **data):
        data = {"state": "known", "source": "Invoice or bill", **data}
        reply = self.post(who or self.seller, self.url + "/dates", kind=kind, earliest=earliest, **data)
        self.assertEqual(reply.status_code, 302, reply.text)
        return self.db("SELECT MAX(id) id FROM age_records WHERE assessment_id=?", self.id)["id"]

    def review(self, id, status="verified", who=None, **data):
        data = {"method": "Checked the original document", "reason": "Matches the invoice.", **data}
        return self.post(who or self.engineer, f"/admin/age/dates/{id}", status=status, **data)

    def upload(self, **change):
        self.assertEqual(self.post(self.seller, self.url + "/reports", document=pdf(), **{**REPORT, "sample_id": self.code + "-A", **change}).status_code, 302)
        return self.db("SELECT * FROM lab_reports WHERE assessment_id=? ORDER BY id DESC", self.id)

    def public(self):
        """Public tab plus every sentence that goes into the PDF."""
        said = []
        with mock.patch.object(passport_pdf.Passport, "multi_cell", autospec=True, side_effect=lambda s, w, h, text, **k: (said.append(text), passport_pdf.FPDF.multi_cell(s, w, h, text, **k))[1]):
            reply = self.guest.get(f"/passport/{self.token}/passport.pdf")
        self.assertTrue(reply.data.startswith(b"%PDF-"))
        page = self.guest.get(f"/passport/{self.token}/age")
        self.assertEqual(page.status_code, 200)
        return page.text, "\n".join(said)

    def test_1_verified_dates(self):
        for kind, when in (("manufactured", "1990"), ("installed", "1991-03")):
            id = self.add(kind, when, document=pdf())
            self.assertEqual(self.review(id).status_code, 302)
        for shown in self.public():
            self.assertIn("1990", shown)
            self.assertIn("Mar 1991", shown)
            self.assertIn("Marked Verified", shown)
            self.assertNotIn("Demo Seller", shown)
            self.assertNotIn("Demo Engineer", shown)
        self.add("manufactured", "1992")  # a change needs a new review
        self.assertIn("Stated as 1992, not checked", self.public()[0])
        self.assertEqual(len(self.all("SELECT 1 FROM age_records WHERE assessment_id=? AND kind='manufactured'", self.id)), 2)

    def test_2_only_an_estimate(self):
        id = self.add("manufactured", "1985", latest="1995")
        self.assertEqual(self.review(id).status_code, 400)  # no evidence, so it cannot be verified
        self.assertEqual(self.review(id, "estimated", method="Documented estimate", uncertainty="plus or minus 5 years").status_code, 302)
        page, file = self.public()
        self.assertIn("1985 to 1995", page)
        self.assertRegex(page, r"(?s)Estimated material age.*?About 30 to 4\d years.*?Estimated")
        self.assertIn("plus or minus 5 years", file)

    def test_3_unknown_age(self):
        self.add("manufactured", state="unknown")
        page, _ = self.public()
        self.assertRegex(page, r"(?s)Estimated material age</h3><p class=\"when\">Unknown")
        self.assertEqual(self.db("SELECT installed.id FROM age_records installed WHERE assessment_id=? AND kind='installed'", self.id), None)  # never copied

    def test_4_report_stays_pending_until_reviewed(self):
        report = self.upload()
        page, file = self.public()
        self.assertIn("1 report waiting for review", page)
        self.assertNotIn("Demo Lab", page + file)
        link = f"/app/evidence/{report['evidence_id']}"
        self.assertEqual(self.guest.get(link).status_code, 302)
        self.assertEqual(self.login("buyer").get(link).status_code, 404)
        self.assertEqual(self.engineer.get(link).data, PDF)
        self.assertIn("attachment", self.seller.get(link).headers["Content-Disposition"])
        data = {**REPORT, "sample_id": self.code + "-A", "lab": "Demo Lab Ltd", "verdict": "accepted", "reason": "Confirmed by phone."}
        self.assertEqual(self.post(self.engineer, f"/admin/age/reports/{report['id']}", **data).status_code, 400)  # must confirm the comparison
        self.assertEqual(self.post(self.engineer, f"/admin/age/reports/{report['id']}", compared="on", **data).status_code, 302)
        self.assertEqual(self.post(self.engineer, f"/admin/age/reports/{report['id']}", compared="on", **data).status_code, 409)
        for shown in self.public():
            self.assertIn("Demo Lab Ltd", shown)
        self.assertIn('lab was &#34;Demo Lab&#34;', self.seller.get(self.url).text)
        self.assertEqual(self.all("SELECT 1 FROM age_records WHERE assessment_id=?", self.id), [])  # a report never sets a date

    def test_5_conflicting_dates(self):
        self.add("manufactured", "2000", document=pdf())
        id = self.add("installed", "1990", document=pdf())
        for shown in self.public():
            self.assertIn("Installed before it was made", shown)
        self.assertEqual(self.review(id).status_code, 409)
        finding = self.db("SELECT * FROM discrepancies WHERE assessment_id=? AND code='order_manufactured_installed'", self.id)
        self.assertEqual(self.post(self.engineer, f"/admin/age/findings/{finding['id']}", status="resolved", reason="Typing mistake.").status_code, 302)
        self.assertEqual(self.review(id).status_code, 409)  # an explanation does not make the dates possible
        self.assertEqual(self.review(self.add("installed", "2001", document=pdf())).status_code, 302)

    def test_6_report_for_another_sample(self):
        report = self.upload(sample_id="SL-999999", material="wood")
        page = self.engineer.get(self.url).text
        self.assertIn("Lab report may be about another sample", page)
        self.assertIn("Lab report names a different material", page)
        self.assertNotIn("SL-999999", "".join(self.public()))  # not public while the report is unreviewed
        self.post(self.engineer, f"/admin/age/reports/{report['id']}", verdict="rejected", reason="Wrong sample.")
        self.assertEqual(self.all("SELECT 1 FROM discrepancies WHERE assessment_id=? AND status='open' AND report_id IS NOT NULL", self.id), [])

    def test_7_missing_lifecycle_records(self):
        self.add("manufactured", "1990")
        self.assertIn("Missing: installation date, recovery date.", self.public()[0])
        self.add("installed", state="never")
        self.add("recovered", "2022")
        self.assertNotIn("Missing:", self.public()[0])
        self.post(self.seller, self.url + "/events", kind="stored", date="2023", notes="Behind my house")
        page, _ = self.public()
        self.assertIn("Stored", page)
        self.assertNotIn("Behind my house", page)

    def test_8_permissions(self):
        id = self.add("manufactured", "1990", document=pdf())
        buyer = self.login("buyer")
        for who in (self.seller, buyer):
            self.assertEqual(self.review(id, who=who).status_code, 403)
        self.assertEqual(self.review(id, who=self.guest).status_code, 302)  # to the sign-in page
        self.assertEqual(self.db("SELECT status FROM age_records WHERE id=?", id)["status"], "unknown")
        self.assertEqual(buyer.get(self.url).status_code, 404)
        self.assertEqual(self.post(self.engineer, self.url + "/dates", kind="manufactured", state="unknown").status_code, 403)
        mine = self.new_batch(self.engineer)
        self.post(self.engineer, f"/app/assessments/{mine}/age/dates", kind="manufactured", state="known", earliest="1990", source="Other", document=pdf())
        own = self.db("SELECT id FROM age_records WHERE assessment_id=?", mine)["id"]
        self.assertEqual(self.review(own).status_code, 403)
        self.assertEqual(self.review(own, who=self.login("admin")).status_code, 302)

    def test_bad_files_and_dates_are_refused(self):
        before = len(list(age.EVIDENCE.iterdir()))
        for change in (dict(document=(io.BytesIO(b"<script>"), "x.pdf")), dict(document=(io.BytesIO(b"%PDF-" + b"0" * age.MAX_FILE + b"%%EOF"), "x.pdf")), dict(earliest="1st May"),
                       dict(earliest="2999"), dict(latest="1980"), dict(source="Trust me"), dict(state="never")):
            data = {"kind": "manufactured", "state": "known", "earliest": "1990", "source": "Other", **change}
            self.assertEqual(self.post(self.seller, self.url + "/dates", **data).status_code, 400, change.keys())
        self.assertEqual(len(list(age.EVIDENCE.iterdir())), before)

    def test_audit_trail_and_submitted_dates_cannot_be_rewritten(self):
        self.add("manufactured", "1990")
        with app.app_context():
            for sql in ("UPDATE age_reviews SET detail='x'", "DELETE FROM age_reviews", "UPDATE age_records SET earliest='1900'",
                        "UPDATE age_records SET status='verified'"):  # no reviewer
                with self.assertRaises(sqlite3.IntegrityError, msg=sql):
                    run(sql)

    def test_ai_only_suggests(self):
        read = {**REPORT, "is_lab_report": True, "sample_id": self.code, "report_date": "last spring"}
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test"}):
            with mock.patch("ai._ask", return_value=read):
                self.post(self.seller, self.url + "/reports", document=pdf(), read="on", lab="Typed Lab", material="")
            report = self.db("SELECT * FROM lab_reports WHERE assessment_id=?", self.id)
            self.assertEqual((report["lab"], report["reference"], report["report_date"], report["status"]), ("Typed Lab", "R-1", "", "pending"))
            conflict = dict(title="Invoice names another street", involved="Invoice", explanation="Differs.", possible=["Moved"], action="Ask.")
            with mock.patch("ai._ask", return_value={"conflicts": [conflict]}) as ask:
                self.post(self.seller, self.url + "/compare")
            self.assertNotIn("Demo Seller", ask.call_args[0][0][-1]["text"])  # names are not sent
        self.assertIn("Suggested by AI", self.engineer.get(self.url).text)
        self.assertNotIn("another street", "".join(self.public()))
        self.assertEqual(self.all("SELECT 1 FROM age_records WHERE assessment_id=?", self.id), [])

    def test_an_older_database_is_upgraded_in_place(self):
        with tempfile.TemporaryDirectory() as folder:
            old = sqlite3.connect(Path(folder) / "second-life.db")
            old.executescript((Path(age.__file__).parent / "schema.sql").read_text())
            old.execute("INSERT INTO users(id,name,email,pw_hash,city,lat,lon) VALUES(1,'A','a@demo.test','x','Pune',0,0)")
            old.execute("INSERT INTO assessments(token,user_id,owner_id,title,material,quantity,answers,score,status,reasons) VALUES('t',1,1,'Old','wood',1,'{\"age\":\"old\"}',90,'reusable','[]')")
            old.commit()
            for _ in range(2):  # starting twice changes nothing more
                subprocess.run([sys.executable, "-c", "import app; assert app.app.test_client().get('/passport/t/age').status_code == 200"], check=True,
                               cwd=Path(age.__file__).parent, env={**os.environ, "SECOND_LIFE_DATA": folder})
            self.assertEqual(old.execute("SELECT title FROM assessments").fetchall(), [("Old",)])
            self.assertEqual(old.execute("SELECT COUNT(*) FROM dating_recommendations").fetchone()[0], 2)
            old.close()


def load_tests(loader, standard, pattern):
    """Passports borrows helpers from test_app.Site without running those tests a second time."""
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(Rules))
    suite.addTests(Passports(name) for name in loader.getTestCaseNames(Passports) if name in vars(Passports))
    return suite


if __name__ == "__main__":
    unittest.main()
