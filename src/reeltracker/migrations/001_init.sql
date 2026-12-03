CREATE TABLE IF NOT EXISTS properties (
  id INTEGER PRIMARY KEY,
  handle TEXT UNIQUE,
  name TEXT NOT NULL,
  grp TEXT,
  submarket TEXT,
  website TEXT,
  ig_id TEXT,
  status TEXT,
  status_detail TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  added_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS account_snapshots (
  id INTEGER PRIMARY KEY,
  property_id INTEGER NOT NULL REFERENCES properties(id),
  captured_at TEXT NOT NULL,
  followers_count INTEGER,
  media_count INTEGER
);
CREATE INDEX IF NOT EXISTS ix_acct_prop ON account_snapshots(property_id, captured_at);

CREATE TABLE IF NOT EXISTS posts (
  id INTEGER PRIMARY KEY,
  ig_media_id TEXT UNIQUE NOT NULL,
  property_id INTEGER NOT NULL REFERENCES properties(id),
  shortcode TEXT,
  permalink TEXT,
  media_type TEXT,
  media_product_type TEXT,
  is_reel INTEGER NOT NULL DEFAULT 0,
  caption TEXT,
  posted_at TEXT NOT NULL,
  first_seen_at TEXT NOT NULL,
  thumbnail_url TEXT,
  media_url_available INTEGER,
  media_status TEXT,
  duration_s REAL,
  last_seen_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_posts_prop ON posts(property_id, posted_at);

CREATE TABLE IF NOT EXISTS snapshots (
  id INTEGER PRIMARY KEY,
  post_id INTEGER NOT NULL REFERENCES posts(id),
  captured_at TEXT NOT NULL,
  age_hours REAL NOT NULL,
  view_count INTEGER,
  like_count INTEGER,
  comments_count INTEGER
);
CREATE INDEX IF NOT EXISTS ix_snap_post ON snapshots(post_id, captured_at);

CREATE TABLE IF NOT EXISTS post_metrics (
  post_id INTEGER PRIMARY KEY REFERENCES posts(id),
  views_1h REAL, views_6h REAL, views_24h REAL, views_72h REAL, views_7d REAL,
  quality_1h TEXT, quality_6h TEXT, quality_24h TEXT, quality_72h TEXT, quality_7d TEXT,
  likes_24h REAL, comments_24h REAL,
  engagement_24h REAL, quality_engagement_24h TEXT,
  views_24h_per_1k_followers REAL,
  latest_views INTEGER, latest_likes INTEGER, latest_comments INTEGER,
  computed_at TEXT
);

CREATE TABLE IF NOT EXISTS classifications (
  id INTEGER PRIMARY KEY,
  post_id INTEGER NOT NULL REFERENCES posts(id),
  created_at TEXT NOT NULL,
  model TEXT,
  category TEXT,
  secondary_category TEXT,
  summary TEXT,
  on_screen_text TEXT,
  features_json TEXT,
  hook_style TEXT,
  has_people INTEGER,
  promo_offer TEXT,
  confidence REAL,
  inputs_used TEXT,
  raw_json TEXT,
  status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_class_post ON classifications(post_id, id);

CREATE TABLE IF NOT EXISTS poll_runs (
  id INTEGER PRIMARY KEY,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  mode TEXT,
  api_calls INTEGER DEFAULT 0,
  new_posts INTEGER DEFAULT 0,
  snapshots INTEGER DEFAULT 0,
  errors_json TEXT,
  max_usage_pct REAL,
  next_interval_minutes INTEGER
);

CREATE TABLE IF NOT EXISTS ai_calls (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL,
  purpose TEXT,
  model TEXT,
  duration_ms INTEGER,
  ok INTEGER,
  error TEXT,
  cost_estimate_usd REAL,
  session_id TEXT
);

CREATE VIEW IF NOT EXISTS current_classifications AS
  SELECT c.* FROM classifications c
  WHERE c.id = (SELECT MAX(c2.id) FROM classifications c2 WHERE c2.post_id = c.post_id);
