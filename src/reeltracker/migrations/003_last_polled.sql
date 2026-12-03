-- When each handle was last fetched by a poll, so paused/skipped handles go first next run.
ALTER TABLE properties ADD COLUMN last_polled_at TEXT;
