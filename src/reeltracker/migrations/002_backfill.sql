-- Per-handle backfill progress (recent reels first, then ~90 days of history).
CREATE TABLE IF NOT EXISTS backfill_state (
  property_id INTEGER PRIMARY KEY REFERENCES properties(id),
  phase TEXT NOT NULL,            -- recent | history | done
  cursor TEXT,                    -- where the next backfill page starts (NULL = from page 1)
  oldest_seen_at TEXT,            -- oldest post timestamp fetched so far
  pages INTEGER NOT NULL DEFAULT 0,
  calls INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT
);

-- Reels discovered by backfill: first seen after their early hours, so no true 24h value.
ALTER TABLE posts ADD COLUMN first_seen_late INTEGER NOT NULL DEFAULT 0;
