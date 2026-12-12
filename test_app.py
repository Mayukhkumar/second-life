"""Run with: python -m unittest"""
import io
import os
import re
import tempfile
import time
import unittest
from unittest import mock

os.environ["SECOND_LIFE_DATA"] = tempfile.mkdtemp()  # must be set before app is imported

from PIL import Image  # noqa: E402

import ai  # noqa: E402
import seed  # noqa: E402
from app import UPLOADS, app, one, rows  # noqa: E402
from logic import assess, haul_radius, match, price_range, score_answers  # noqa: E402

BEST = dict(age="new", connection="loose", dismantling="hand", condition=["cracks", "edges", "water", "dimensions", "usage"], handling="covered", maintenance="maintained")


class Ai(unittest.TestCase):
    def test_daily_limit_stops_paid_calls(self):
        with mock.patch.object(ai, "used", [time.time()] * ai.DAILY_LIMIT), mock.patch("anthropic.Anthropic") as client:
            self.assertIn("limit", ai.project_plan("a shed")["error"])
            client.assert_not_called()


class Logic(unittest.TestCase):
    def test_scores_and_results(self):
        self.assertGreaterEqual(assess("bricks", BEST)[0], 99)
        self.assertEqual(sum(top for _, _, top in score_answers("wood", BEST)), 100)
        self.assertEqual(assess("bricks", {**BEST, "condition": ["edges", "water", "dimensions", "usage"]})[1], "needs_inspection")
        worst = dict(age="aged", connection="welded", dismantling="demolition", condition=[], handling="pile", maintenance="unknown")
        self.assertEqual(assess("wood", worst)[1], "not_recommended")

    def test_photo_report_can_only_hold_back_a_listing(self):
        report = dict(shows_material=True, material="bricks", condition_score=100, severe_damage=False)
        self.assertEqual(assess("bricks", BEST, report)[1], "reusable")
        for change in (dict(severe_damage=True), dict(material="wood"), dict(shows_material=False)):
            self.assertEqual(assess("bricks", BEST, {**report, **change})[1], "needs_inspection")
        self.assertEqual(assess("bricks", BEST, {"error": "off"}), assess("bricks", BEST))

    def test_match_splits_an_order_and_reports_what_is_missing(self):
        batch = dict(material="wood", price=100)
        pool = [dict(batch, id=1, score=90, quantity=30, distance=4), dict(batch, id=2, score=70, quantity=25, distance=8),
                dict(batch, id=3, score=95, quantity=99, distance=80), dict(batch, id=4, score=50, quantity=99, distance=1)]
        need = dict(material="wood", quantity=50, min_grade="B")
        picks, short = match(need, pool, 50)
        self.assertEqual([(p["id"], p["take"]) for p in picks], [(1, 30), (2, 20)])
        self.assertEqual(short, 0)
        self.assertEqual(match({**need, "quantity": 60}, pool, 50)[1], 5)

    def test_price_and_radius(self):
        self.assertLess(price_range("wood", 40)[1], price_range("wood", 95)[1])
        self.assertGreater(price_range("wood", 90, [900, 900, 900])[0], price_range("wood", 90)[0])
        self.assertTrue(5 <= haul_radius("bricks", 10, 0) < haul_radius("steel", 100, 350) <= 200)


class Site(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with app.app_context():
            if not one("SELECT 1 FROM users"):
                seed.seed()

    def setUp(self):
        no_ai = mock.patch("ai._ask", return_value={"error": "AI is off in tests."})
        no_ai.start()
        self.addCleanup(no_ai.stop)

    def login(self, who):
        c = app.test_client()
        self.assertEqual(self.post(c, "/login", email=f"{who}@demo.test", password=seed.PASSWORD).status_code, 302)
        return c

    def post(self, c, url, **data):
        with c.session_transaction() as s:
            s.setdefault("csrf", "t")
            data["csrf"] = s["csrf"]
        return c.post(url, data=data, content_type="multipart/form-data")

    def db(self, sql, *args):
        with app.app_context():
            return one(sql, *args)

    def photo(self):
        data = io.BytesIO()
        Image.new("RGB", (40, 40), "red").save(data, "PNG")
        data.seek(0)
        return data, "x.png"

    def new_batch(self, c, **change):
        data = {**BEST, "material": "bricks", "title": "Test batch", "quantity": 10, "photos": self.photo(), **change}
        return int(self.post(c, "/app/assessments/new", **data).location.rsplit("/", 1)[1])

    def test_every_page_opens(self):
        admin, guest = self.login("admin"), app.test_client()
        project = self.post(admin, "/app/projects", description="a dog house").location
        public = {"/", "/about", "/how-it-works", "/marketplace", "/workers", "/login", "/signup"}
        for rule in app.url_map.iter_rules():
            if "GET" in rule.methods and not rule.arguments:
                self.assertEqual(admin.get(rule.rule).status_code, 200, rule.rule)
                self.assertEqual(guest.get(rule.rule).status_code, 200 if rule.rule in public else 302, rule.rule)
        token = self.db("SELECT token FROM assessments")["token"]
        for url in ("/marketplace/1", f"/passport/{token}", f"/passport/{token}/age", f"/passport/{token}/passport.pdf", "/marketplace?q=door&near=Mysuru&radius=200&grade=B&sort=price"):
            self.assertEqual(guest.get(url).status_code, 200, url)
        for url in ("/app/assessments/1", "/app/assessments/1/age", project):
            self.assertEqual(admin.get(url).status_code, 200, url)

    def test_access_rules(self):
        buyer, engineer = self.login("buyer"), self.login("engineer")
        for url in ("/admin", "/admin/users", "/admin/listings", "/admin/inspections"):
            self.assertEqual(buyer.get(url).status_code, 403, url)
        self.assertEqual(engineer.get("/admin/inspections").status_code, 200)
        self.assertEqual(engineer.get("/admin/users").status_code, 403)
        self.assertEqual(buyer.get("/app/assessments/1").status_code, 404)
        self.assertEqual(buyer.post("/logout", data={"csrf": "wrong"}).status_code, 400)
        self.assertEqual(self.post(app.test_client(), "/login?next=//evil.test", email="buyer@demo.test", password=seed.PASSWORD).location, "/app/dashboard")

    def test_sign_up_never_grants_a_role(self):
        c = app.test_client()
        self.post(c, "/signup", name="New", email="new@demo.test", password="long enough", kind="individual", city="Pune", role="admin")
        self.assertEqual(self.db("SELECT role FROM users WHERE email='new@demo.test'")["role"], "user")

    def test_sell_a_whole_batch(self):
        seller, admin, buyer = self.login("seller"), self.login("admin"), self.login("buyer")
        a = self.new_batch(seller)
        self.assertIn("AI is off in tests.", seller.get(f"/app/assessments/{a}").text)
        self.post(seller, f"/app/assessments/{a}/list", price=7)
        l = self.db("SELECT id FROM listings WHERE assessment_id=?", a)["id"]
        self.assertEqual(buyer.get(f"/marketplace/{l}").status_code, 404)
        self.post(admin, "/admin/listings", id=l, action="live")
        self.assertEqual(buyer.get(f"/marketplace/{l}").status_code, 200)
        for _ in range(2):
            self.post(buyer, f"/marketplace/{l}/request", quantity=10)
        self.assertNotIn("seller@demo.test", buyer.get("/app/requests").text)
        with app.app_context():
            first, second = [r["id"] for r in rows("SELECT id FROM requests WHERE listing_id=? ORDER BY id", l)]
        self.assertEqual(self.post(buyer, f"/app/requests/{first}", action="accepted").status_code, 404)
        self.assertEqual(self.post(seller, f"/app/requests/{first}", action="accepted").status_code, 302)
        self.assertEqual(self.post(seller, f"/app/requests/{second}", action="accepted").status_code, 409)  # nothing left
        self.assertEqual(self.db("SELECT status FROM requests WHERE id=?", second)["status"], "pending")
        self.assertEqual(self.db("SELECT status, quantity FROM listings WHERE id=?", l), {"status": "sold", "quantity": 0})
        self.assertIn("seller@demo.test", buyer.get("/app/requests").text)
        passport = app.test_client().get(f"/passport/{self.db('SELECT token FROM assessments WHERE id=?', a)['token']}").text
        self.assertRegex(passport, r"Current owner</dt><dd>A buyer")
        self.assertNotRegex(passport, "Demo (Buyer|Seller)")  # no names for visitors who are not signed in

    def test_buyer_and_seller_negotiate_in_a_chat(self):
        seller, buyer, other, admin = (self.login(w) for w in ("seller", "northside", "lakeview", "admin"))
        ids = {w: self.db("SELECT id FROM users WHERE email=?", f"{w}@demo.test")["id"] for w in ("seller", "northside")}
        a = self.new_batch(seller)
        self.post(seller, f"/app/assessments/{a}/list", price=10)
        l = self.db("SELECT id FROM listings WHERE assessment_id=?", a)["id"]
        url = f"/app/chats/{l}/{ids['northside']}"
        self.assertEqual(buyer.get(url).status_code, 404)  # not live yet
        self.post(admin, "/admin/listings", id=l, action="live")
        self.assertEqual(seller.get(url).status_code, 404)  # only a buyer can start
        self.assertEqual(seller.get(f"/app/chats/{l}/{ids['seller']}").status_code, 404)

        for words in ("Is 7 possible?", "<b>Please</b>"):
            self.assertEqual(self.post(buyer, url, action="message", message=words).status_code, 302)
        self.assertEqual(self.post(buyer, url, action="message", message=" ").status_code, 400)
        self.assertEqual(self.db("SELECT COUNT(*) n FROM notifications WHERE user_id=? AND link=?", ids["seller"], url)["n"], 1)
        self.assertIn("&lt;b&gt;Please", seller.get(url).text)
        for who in (other, admin):  # private to the two of them
            self.assertEqual(who.get(url).status_code, 404)
            self.assertEqual(self.post(who, url, action="message", message="hi").status_code, 404)
            self.assertNotIn("Please", who.get("/app/chats").text)
        self.assertEqual(app.test_client().get(url).status_code, 302)

        offers = []
        for who, price in ((buyer, 7), (seller, 9), (buyer, 8)):
            self.assertEqual(self.post(who, url, action="offer", quantity=4, price=price).status_code, 302)
            offers.append(self.db("SELECT MAX(id) id FROM messages")["id"])
        self.assertEqual(self.post(buyer, url, action="offer", quantity=11, price=8).status_code, 400)  # only 10 exist
        self.assertEqual(self.post(buyer, f"/app/offers/{offers[1]}", action="accepted").status_code, 409)  # replaced
        self.assertEqual(self.post(buyer, f"/app/offers/{offers[2]}", action="accepted").status_code, 403)  # own offer
        self.assertEqual(self.post(other, f"/app/offers/{offers[2]}", action="accepted").status_code, 404)
        self.assertNotIn("seller@demo.test", buyer.get("/app/requests").text)
        self.assertEqual(self.post(seller, f"/app/offers/{offers[2]}", action="accepted").status_code, 302)
        self.assertEqual(self.post(seller, f"/app/offers/{offers[2]}", action="accepted").status_code, 409)
        self.assertEqual(self.db("SELECT quantity, status FROM listings WHERE id=?", l), {"quantity": 6, "status": "live"})
        self.assertEqual(self.db("SELECT quantity, price, from_id, status FROM requests WHERE listing_id=?", l),
                         {"quantity": 4, "price": 8, "from_id": ids["northside"], "status": "accepted"})
        self.assertIn("seller@demo.test", buyer.get("/app/requests").text)

        # The buyer can accept the seller's offer too, but not once the pieces are gone.
        self.post(seller, url, action="offer", quantity=6, price=9)
        last = self.db("SELECT MAX(id) id FROM messages")["id"]
        self.post(buyer, f"/marketplace/{l}/request", quantity=1)
        self.post(seller, f"/app/requests/{self.db('SELECT MAX(id) id FROM requests')['id']}", action="accepted")
        self.assertEqual(self.post(buyer, f"/app/offers/{last}", action="accepted").status_code, 409)
        self.assertEqual(self.db("SELECT status FROM messages WHERE id=?", last)["status"], "open")
        self.post(seller, url, action="offer", quantity=5, price=9)
        self.assertEqual(self.post(buyer, f"/app/offers/{last + 1}", action="accepted").status_code, 302)
        self.assertEqual(self.db("SELECT owner_id, status FROM assessments WHERE id=?", a)["owner_id"], None)  # bought in parts
        self.assertEqual(self.post(buyer, url, action="offer", quantity=1, price=9).status_code, 409)  # sold out
        self.assertEqual(self.post(buyer, url, action="message", message="See you at 5").status_code, 302)

    def test_inspection_opens_the_way_to_list(self):
        seller, engineer = self.login("seller"), self.login("engineer")
        a = self.new_batch(seller, condition=["edges"])
        self.assertEqual(self.post(seller, f"/app/assessments/{a}/list", price=7).status_code, 400)
        self.post(engineer, "/admin/inspections", id=a, verdict="reusable", note="Only hairline marks.")
        self.assertEqual(self.post(seller, f"/app/assessments/{a}/list", price=7).status_code, 302)

    def test_bad_input(self):
        c = self.login("seller")
        good = {**BEST, "material": "bricks", "title": "x", "quantity": 1}
        self.assertIn("at least one photo", self.post(c, "/app/assessments/new", **good).text)
        for change in (dict(quantity=0), dict(quantity="many"), dict(material="gold"), dict(age=""), dict(photos=(io.BytesIO(b"not a photo"), "x.jpg"))):
            self.assertEqual(self.post(c, "/app/assessments/new", **{**good, "photos": self.photo(), **change}).status_code, 400, change)

    def test_project_builder_recommends_batches(self):
        c = self.login("buyer")
        page = c.get(self.post(c, "/app/projects", description="I want a treehouse").location).text
        self.assertIn("standard list", page)
        self.assertRegex(re.sub(r"\s+", " ", page), r"Recommended:</b> .*covers? all 50")

    def test_a_new_worker_sees_jobs_and_can_ask_for_one(self):
        buyer, worker = self.login("buyer"), app.test_client()
        signup = dict(name="Asha", password="long enough", kind="worker", trade="Painter", rate=900, work_radius=25, city="Pune")
        page = worker.get(self.post(worker, "/signup", email="asha@demo.test", **signup).location).text
        self.assertIn("Work for you", page)
        self.assertNotIn("New assessment", page)
        self.assertRegex(page, r"(?s)No open painter jobs within 25 km.*Further away.*Steel gate")
        self.assertNotIn("Treehouse", page)  # needs a carpenter

        url = self.post(buyer, "/app/projects", description="Paint my shed").location
        job = int(url.rsplit("/", 1)[1])
        self.assertNotIn("Paint my shed", worker.get("/app/dashboard").text)  # private until posted
        self.assertEqual(self.post(worker, f"/app/jobs/{job}/apply").status_code, 404)
        self.assertEqual(self.post(buyer, url, action="post_job").status_code, 400)
        self.post(buyer, url, action="post_job", trades="Painter")
        page = worker.get("/app/dashboard").text
        self.assertIn("Paint my shed", page)
        self.assertNotIn("buyer@demo.test", page)
        self.assertEqual(self.post(buyer, f"/app/jobs/{job}/apply").status_code, 404)  # not a worker
        self.assertEqual(self.post(worker, f"/app/jobs/{job}/apply", message="Free on Monday").status_code, 302)
        self.assertEqual(self.post(worker, f"/app/jobs/{job}/apply").status_code, 409)

        self.assertIn("Free on Monday", buyer.get("/app/requests").text)
        self.post(buyer, f"/app/requests/{self.db('SELECT id FROM requests WHERE project_id=?', job)['id']}", action="accepted")
        self.assertIn("buyer@demo.test", worker.get("/app/requests").text)
        self.post(buyer, url, action="close_job")
        self.assertNotIn("Paint my shed", worker.get("/app/dashboard").text)
        self.assertEqual(self.post(buyer, url, action="delete").status_code, 302)
        self.assertEqual(worker.get("/app/requests").status_code, 200)

    def test_ai_detects_the_material_in_a_photo(self):
        c = self.login("seller")
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            self.assertNotIn("data-detect", c.get("/app/assessments/new").text)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test"}):
            self.assertIn("data-detect", c.get("/app/assessments/new").text)
        before = len(list(UPLOADS.iterdir()))
        found = dict(shows_material=True, material="steel", condition_score=80, damage=[], severe_damage=False, confidence="high", summary="Rods.")
        with mock.patch("ai._ask", return_value=found):
            self.assertEqual(self.post(c, "/app/detect", photo=self.photo()).json["label"], "Steel / Iron")
        self.assertIn("error", self.post(c, "/app/detect", photo=self.photo()).json)
        self.assertEqual(len(list(UPLOADS.iterdir())), before)  # nothing left behind
        self.assertEqual(self.post(c, "/app/detect").status_code, 400)
        self.assertEqual(self.post(app.test_client(), "/app/detect", photo=self.photo()).status_code, 302)

    def test_public_entry_point_uses_https_and_the_visitor_address(self):
        import wsgi
        with mock.patch.object(wsgi, "app", lambda environ, start: environ):
            environ = wsgi.application({"REMOTE_ADDR": "10.0.0.1", "HTTP_X_REAL_IP": "203.0.113.9", "wsgi.url_scheme": "http"}, None)
        self.assertEqual((environ["wsgi.url_scheme"], environ["REMOTE_ADDR"]), ("https", "203.0.113.9"))


if __name__ == "__main__":
    unittest.main()
