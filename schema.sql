CREATE TABLE users(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE COLLATE NOCASE, pw_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'user' CHECK(role IN('user','engineer','admin')),
  kind TEXT NOT NULL DEFAULT 'individual' CHECK(kind IN('individual','company','worker')),
  phone TEXT NOT NULL DEFAULT '', city TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,
  trade TEXT, rate INTEGER, work_radius INTEGER, active INTEGER NOT NULL DEFAULT 1,
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE assessments(
  id INTEGER PRIMARY KEY, token TEXT NOT NULL UNIQUE, user_id INTEGER NOT NULL REFERENCES users(id),
  owner_id INTEGER REFERENCES users(id), -- NULL once a batch has been split between buyers
  title TEXT NOT NULL, material TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity>0),
  source TEXT NOT NULL DEFAULT '', previous_use TEXT NOT NULL DEFAULT '', made_year INTEGER,
  answers TEXT NOT NULL, ai TEXT, score INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN('reusable','needs_inspection','not_recommended')),
  reasons TEXT NOT NULL, inspector_id INTEGER REFERENCES users(id), created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE photos(id INTEGER PRIMARY KEY, assessment_id INTEGER NOT NULL REFERENCES assessments(id), filename TEXT NOT NULL);
CREATE TABLE events(id INTEGER PRIMARY KEY, assessment_id INTEGER NOT NULL REFERENCES assessments(id), text TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE listings(
  id INTEGER PRIMARY KEY, assessment_id INTEGER NOT NULL UNIQUE REFERENCES assessments(id), seller_id INTEGER NOT NULL REFERENCES users(id),
  description TEXT NOT NULL DEFAULT '', price INTEGER NOT NULL CHECK(price>=0), -- rupees per unit
  quantity INTEGER NOT NULL CHECK(quantity>=0),
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN('pending','live','rejected','withdrawn','sold')),
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
-- listing_id NULL means work: a hire request to a worker, or with project_id a worker asking for that job
CREATE TABLE requests(
  id INTEGER PRIMARY KEY, listing_id INTEGER REFERENCES listings(id), from_id INTEGER NOT NULL REFERENCES users(id), to_id INTEGER NOT NULL REFERENCES users(id),
  quantity INTEGER, price INTEGER, message TEXT NOT NULL DEFAULT '', reply TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN('pending','accepted','declined')),
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL);
CREATE UNIQUE INDEX one_application ON requests(from_id, project_id);
CREATE TABLE projects(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), description TEXT NOT NULL, name TEXT NOT NULL,
  plan TEXT NOT NULL, -- JSON; "hiring" is true while the job is shown to workers
  radius INTEGER NOT NULL DEFAULT 50, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE notifications(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), text TEXT NOT NULL, link TEXT NOT NULL,
  seen INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
