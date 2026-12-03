-- Feed posts (photos, carousels) are tracked like reels. Every fetch stores the post's current counts,
-- so posts older than the snapshot window still show likes/comments "so far".
ALTER TABLE posts ADD COLUMN latest_view_count INTEGER;
ALTER TABLE posts ADD COLUMN latest_like_count INTEGER;
ALTER TABLE posts ADD COLUMN latest_comments_count INTEGER;
ALTER TABLE posts ADD COLUMN counts_at TEXT;
ALTER TABLE post_metrics ADD COLUMN engagement_24h_per_1k_followers REAL;
