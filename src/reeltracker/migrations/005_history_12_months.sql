-- History now goes back 12 months (was 90 days): handles that stopped at the old cutoff, and still have
-- older pages (a saved cursor), continue from where they stopped.
UPDATE backfill_state SET phase='history'
WHERE phase='done' AND cursor IS NOT NULL AND oldest_seen_at > strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-365 days');
