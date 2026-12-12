-- Chat between a buyer and the seller of one listing. Runs at every start, like schema_age.sql.
-- A message with a quantity is an offer: price is rupees per unit, and only the newest one can be open.
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, listing_id INTEGER NOT NULL REFERENCES listings(id), buyer_id INTEGER NOT NULL REFERENCES users(id),
  from_id INTEGER NOT NULL REFERENCES users(id), text TEXT NOT NULL DEFAULT '', quantity INTEGER CHECK(quantity>0), price INTEGER CHECK(price>=0),
  status TEXT NOT NULL DEFAULT '' CHECK(status IN('','open','accepted','declined','replaced')), created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS messages_chat ON messages(listing_id, buyer_id);
