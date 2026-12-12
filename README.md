# Second Life

A marketplace for reusable construction materials. Sellers answer seven questions and add photos, the app scores the batch, and buyers nearby can find it. Every batch gets a QR material passport.

## Run it

Needs Python 3.12 or newer.

```
python -m pip install -r requirements.txt
python seed.py
python app.py
```

Open http://localhost:5000. `seed.py` adds demo people and materials to an empty database. The accounts and their shared password are at the top of that file. Skip it for a real site: those accounts include an admin.

To make the first admin without demo data, sign up and then run:

```
python -c "import sqlite3; d = sqlite3.connect('instance/second-life.db'); d.execute('UPDATE users SET role=\'admin\' WHERE email=?', ['you@example.com']); d.commit()"
```

Run the tests with `python -m unittest`.

## Turn on the AI

Photo checks and custom project plans use Claude. Set `ANTHROPIC_API_KEY` before starting the app. Photos and project descriptions are then sent to the Claude API, and each call costs money.

Without it the site still works: scores come from the questionnaire alone, and the project builder uses standard lists for treehouses, dog houses, sheds, greenhouses, furniture and walls.

## Scan QR codes with a phone

A QR code holds the address the site was opened with, so one made on `localhost` only works on this computer. Set `HOST=0.0.0.0`, start the app, and open it through the computer's Wi-Fi address, such as `http://192.168.1.20:5000`.

## How it decides

All of this is in `logic.py`.

- **Score:** condition 50, dismantling 12, age 10, connection 10, handling 10, maintenance 8. Photos count for 30% of the total when the photo check runs.
- **Result:** below 40 is not recommended. Below 65, or any sign of cracks, water damage or a photo mismatch, goes to an engineer. Everything else can be listed once an admin approves it.
- **Price:** a guide price per material, adjusted for the score and blended with similar listings once there are three. The guide prices and weights are hand-set estimates, not trained on sales data.
- **Project matches:** 40% quality, 35% price, 25% distance.

## Before it goes public

The app runs on Flask's development server. Put it behind a production server with HTTPS, set `HTTPS_ONLY=1` and `SECRET_KEY`, and back up the `instance` folder, which holds the database and photos. There is no password reset or online payment.
