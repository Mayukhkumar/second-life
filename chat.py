"""Private chat between a buyer and a seller about one listing, with price offers either side can accept."""
from flask import abort, flash, g, redirect, render_template, request, url_for

from app import LISTING, app, choice, complete_sale, db, get_or_404, login_required, notify, number, one, rows, run, text


def conversation(id, buyer_id):
    """(listing, buyer, the other person's id). Only the two of them get in, and only a buyer can start."""
    l = get_or_404(LISTING + "WHERE l.id=?", id)
    buyer = get_or_404("SELECT id, name, city FROM users WHERE id=?", buyer_id)
    started = one("SELECT 1 FROM messages WHERE listing_id=?1 AND buyer_id=?2 UNION SELECT 1 FROM requests WHERE listing_id=?1 AND from_id=?2", id, buyer_id)
    me = g.user["id"]
    if buyer_id == l["seller_id"] or me not in (buyer_id, l["seller_id"]) or not (started or (me == buyer_id and l["status"] == "live")):
        abort(404)
    return l, buyer, l["seller_id"] if me == buyer_id else buyer_id


def tell(person, message, link):
    """One alert per chat until it is read, however many messages arrive."""
    if not one("SELECT 1 FROM notifications WHERE user_id=? AND link=? AND seen=0", person, link):
        notify(person, message, link)


@app.get("/app/chats")
@login_required
def chats():
    return render_template("chats.html", items=rows("""SELECT m.*, a.title, l.seller_id, u.name other,
        EXISTS(SELECT 1 FROM notifications n WHERE n.user_id=?1 AND n.seen=0 AND n.link='/app/chats/' || m.listing_id || '/' || m.buyer_id) unread
        FROM messages m JOIN listings l ON l.id=m.listing_id JOIN assessments a ON a.id=l.assessment_id
        JOIN users u ON u.id=CASE WHEN m.buyer_id=?1 THEN l.seller_id ELSE m.buyer_id END
        WHERE ?1 IN (m.buyer_id, l.seller_id) AND m.id=(SELECT MAX(id) FROM messages x WHERE x.listing_id=m.listing_id AND x.buyer_id=m.buyer_id)
        ORDER BY m.id DESC""", g.user["id"]))


@app.route("/app/chats/<int:id>/<int:buyer_id>", methods=["GET", "POST"])
@login_required
def chat(id, buyer_id):
    l, buyer, other = conversation(id, buyer_id)
    link = url_for("chat", id=id, buyer_id=buyer_id)
    if request.method == "POST":
        offer = choice("action", ("message", "offer")) == "offer"
        if offer and l["status"] != "live":
            abort(409, "This listing is closed, so no new offers can be made.")
        quantity, price = (number("quantity", 1, l["quantity"]), number("price", 0, 10**7)) if offer else (None, None)
        if offer:
            run("UPDATE messages SET status='replaced' WHERE listing_id=? AND buyer_id=? AND status='open'", id, buyer_id)
        run("INSERT INTO messages(listing_id,buyer_id,from_id,text,quantity,price,status) VALUES(?,?,?,?,?,?,?)",
            id, buyer_id, g.user["id"], text("message", 1000, not offer), quantity, price, "open" if offer else "")
        tell(other, f"{g.user['name']} {'made an offer' if offer else 'wrote to you'} about {l['title']}", link)
        db().commit()
        return redirect(link + "#latest")
    run("UPDATE notifications SET seen=1 WHERE user_id=? AND link=? AND seen=0", g.user["id"], link)
    db().commit()
    return render_template("chat.html", l=l, buyer=buyer, messages=rows("SELECT * FROM messages WHERE listing_id=? AND buyer_id=? ORDER BY id", id, buyer_id),
                           other=buyer["name"] if other == buyer_id else l["seller"])


@app.post("/app/offers/<int:id>")
@login_required
def answer_offer(id):
    m = get_or_404("SELECT * FROM messages WHERE id=? AND quantity IS NOT NULL", id)
    l, buyer, other = conversation(m["listing_id"], m["buyer_id"])
    if m["from_id"] == g.user["id"]:
        abort(403, "The other person has to answer your offer.")
    status = choice("action", ("accepted", "declined"))
    if not run("UPDATE messages SET status=? WHERE id=? AND status='open'", status, id).rowcount:
        abort(409, "This offer has already been answered or replaced by a newer one.")
    if status == "accepted":
        # An accepted request is what inventory, reports and contact sharing are built on.
        run("INSERT INTO requests(listing_id,from_id,to_id,quantity,price,message,status) VALUES(?,?,?,?,?,'Agreed in chat','accepted')",
            l["id"], buyer["id"], l["seller_id"], m["quantity"], m["price"])
        complete_sale(l["id"], buyer["id"], m["quantity"])
        flash("Deal agreed. You can now see each other's contact details under Requests.")
    link = url_for("chat", id=l["id"], buyer_id=buyer["id"])
    notify(other, f"{g.user['name']} {status} your offer for {l['title']}", link)
    db().commit()
    return redirect(link + "#latest")
