# Second Life

A marketplace for reusable construction materials. Sellers answer seven questions and add photos, the app scores the batch, and buyers nearby can find it. Every batch gets a QR material passport.

## Run it

Needs Python 3.12 or newer.

```
python -m pip install -r requirements.txt
python seed.py
python app.py
```

Open http://localhost:5000. `seed.py` adds demo people and materials to an empty database. It prints one random password for all of them, so save it. The accounts are listed in that file and include `admin@demo.test`.

To make the first admin without demo data, sign up and then run:

```
python -c "import sqlite3; d = sqlite3.connect('instance/second-life.db'); d.execute('UPDATE users SET role=\'admin\' WHERE email=?', ['you@example.com']); d.commit()"
```

Run the tests with `python -m unittest`.

## Turn on the AI

Detecting a material from a photo, photo checks and custom project plans use Claude. Set `ANTHROPIC_API_KEY` before starting the app, or save the key in `instance/anthropic.key`, which git ignores. Photos and project descriptions are then sent to the Claude API, and each call costs money. The app stops after 100 calls in 24 hours; change that with `AI_DAILY_LIMIT`, and set a spending limit in the Claude Console too.

Without it the site still works: scores come from the questionnaire alone, and the project builder uses standard lists for treehouses, dog houses, sheds, greenhouses, furniture and walls.

## Scan QR codes with a phone

A QR code holds the address the site was opened with, so one made on `localhost` only works on this computer. Set `HOST=0.0.0.0`, start the app, and open it through the computer's Wi-Fi address, such as `http://192.168.1.20:5000`.

## How it decides

All of this is in `logic.py`.

- **Score:** condition 50, dismantling 12, age 10, connection 10, handling 10, maintenance 8. Photos count for 30% of the total when the photo check runs.
- **Result:** below 40 is not recommended. Below 65, or any sign of cracks, water damage or a photo mismatch, goes to an engineer. Everything else can be listed once an admin approves it.
- **Price:** a guide price per material, adjusted for the score and blended with similar listings once there are three. The guide prices and weights are hand-set estimates, not trained on sales data.
- **Project matches:** 40% quality, 35% price, 25% distance.

## Put it online

These steps use a free [PythonAnywhere](https://www.pythonanywhere.com) account, which keeps the database and photos on disk. Replace `YOURNAME` with your username there.

1. On the **Consoles** page open a **Bash** console and run:

   ```
   git clone https://github.com/Mayukhkumar/second-life.git
   mkvirtualenv --python=/usr/bin/python3.13 second-life
   cd ~/second-life
   pip install -r requirements.txt
   python seed.py
   ```

   Save the password it prints. To start empty instead, skip `seed.py` and make the first admin as shown above.
2. On the **Web** page choose **Add a new web app**, **Manual configuration**, **Python 3.13**.
3. Under **Virtualenv** enter `second-life`.
4. Open the **WSGI configuration file** linked on that page, replace everything in it with this, and save:

   ```
   import sys
   sys.path.insert(0, "/home/YOURNAME/second-life")
   from wsgi import application
   ```
5. Turn on **Force HTTPS**, then press **Reload**.

The site is at `https://YOURNAME.pythonanywhere.com`. A free site has 512 MB of space and is switched off after a month unless you renew it on the **Web** page.

To update it, run `cd ~/second-life && git pull` in the console and press **Reload**. Back up the `instance` folder, which holds the database and photos. There is no password reset or online payment.
