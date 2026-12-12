-- Age verification. Runs at every start, so new and older databases both get it. Every row belongs to one batch (assessments.id).
-- Dates are TEXT as given: 2004, 2004-06 or 2004-06-15. The newest age_records row of a kind is the current one.
CREATE TABLE IF NOT EXISTS evidence(
  id INTEGER PRIMARY KEY, assessment_id INTEGER NOT NULL REFERENCES assessments(id), filename TEXT NOT NULL UNIQUE, original_name TEXT NOT NULL,
  mime TEXT NOT NULL CHECK(mime IN('application/pdf','image/jpeg','image/png')), size INTEGER NOT NULL, sha256 TEXT NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id), created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS age_records(
  id INTEGER PRIMARY KEY, assessment_id INTEGER NOT NULL REFERENCES assessments(id), kind TEXT NOT NULL CHECK(kind IN('manufactured','installed','recovered')),
  state TEXT NOT NULL CHECK(state IN('known','unknown','never')), earliest TEXT, latest TEXT,
  source TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', evidence_id INTEGER REFERENCES evidence(id),
  user_id INTEGER NOT NULL REFERENCES users(id), created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  status TEXT NOT NULL DEFAULT 'unknown' CHECK(status IN('verified','estimated','unknown')),
  method TEXT NOT NULL DEFAULT '', uncertainty TEXT NOT NULL DEFAULT '', reviewer_id INTEGER REFERENCES users(id), reviewed TEXT,
  CHECK((state='known')=(earliest IS NOT NULL AND latest IS NOT NULL)),
  CHECK(status='unknown' OR (reviewer_id IS NOT NULL AND reviewed IS NOT NULL AND state!='unknown')));
CREATE TABLE IF NOT EXISTS lifecycle_events(
  id INTEGER PRIMARY KEY, assessment_id INTEGER NOT NULL REFERENCES assessments(id), kind TEXT NOT NULL, date TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
  user_id INTEGER NOT NULL REFERENCES users(id), created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS lab_reports(
  id INTEGER PRIMARY KEY, assessment_id INTEGER NOT NULL REFERENCES assessments(id), evidence_id INTEGER NOT NULL REFERENCES evidence(id),
  lab TEXT NOT NULL, reference TEXT NOT NULL, sample_id TEXT NOT NULL, material TEXT NOT NULL DEFAULT '', method TEXT NOT NULL, report_date TEXT NOT NULL,
  findings TEXT NOT NULL, dated_from TEXT NOT NULL DEFAULT '', dated_to TEXT NOT NULL DEFAULT '', -- manufacturing range stated by the lab
  extracted TEXT, -- JSON read by AI, never trusted until a reviewer accepts the report
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN('pending','accepted','rejected')), reason TEXT NOT NULL DEFAULT '',
  user_id INTEGER NOT NULL REFERENCES users(id), created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, reviewer_id INTEGER REFERENCES users(id), reviewed TEXT,
  CHECK(status='pending' OR (reviewer_id IS NOT NULL AND reviewed IS NOT NULL)));
CREATE TABLE IF NOT EXISTS dating_recommendations(
  id INTEGER PRIMARY KEY, assessment_id INTEGER NOT NULL REFERENCES assessments(id), method TEXT NOT NULL,
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(assessment_id, method));
CREATE TABLE IF NOT EXISTS discrepancies(
  id INTEGER PRIMARY KEY, assessment_id INTEGER NOT NULL REFERENCES assessments(id), report_id INTEGER REFERENCES lab_reports(id),
  found_by TEXT NOT NULL CHECK(found_by IN('rule','ai')), code TEXT NOT NULL, title TEXT NOT NULL, involved TEXT NOT NULL, explanation TEXT NOT NULL,
  possible TEXT NOT NULL, action TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open' CHECK(status IN('open','resolved','dismissed','cleared')),
  resolution TEXT NOT NULL DEFAULT '', reviewer_id INTEGER REFERENCES users(id), reviewed TEXT, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(assessment_id, code, involved));
CREATE TABLE IF NOT EXISTS age_reviews(
  id INTEGER PRIMARY KEY, assessment_id INTEGER NOT NULL REFERENCES assessments(id), action TEXT NOT NULL, detail TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
  public INTEGER NOT NULL DEFAULT 0, user_id INTEGER NOT NULL REFERENCES users(id), created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS age_records_batch ON age_records(assessment_id, kind);
CREATE TRIGGER IF NOT EXISTS age_reviews_no_update BEFORE UPDATE ON age_reviews BEGIN SELECT RAISE(ABORT, 'The audit trail cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS age_reviews_no_delete BEFORE DELETE ON age_reviews BEGIN SELECT RAISE(ABORT, 'The audit trail cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS age_records_keep_dates BEFORE UPDATE OF assessment_id, kind, state, earliest, latest, source, notes, evidence_id, user_id, created ON age_records
  BEGIN SELECT RAISE(ABORT, 'Submitted dates cannot be changed, add a new record'); END;
