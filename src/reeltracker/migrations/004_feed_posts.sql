-- Feed posts (photos, carousels) are tracked like reels. A post's counts are stored when it is first
-- collected (not refreshed later), so posts older than the snapshot window still show numbers.
ALTER TABLE posts ADD COLUMN latest_view_count INTEGER;
ALTER TABLE posts ADD COLUMN latest_like_count INTEGER;
ALTER TABLE posts ADD COLUMN latest_comments_count INTEGER;
ALTER TABLE posts ADD COLUMN counts_at TEXT;
ALTER TABLE post_metrics ADD COLUMN engagement_24h_per_1k_followers REAL;
