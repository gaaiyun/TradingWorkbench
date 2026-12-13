-- First observation of this headline version. Older rows retain only their last known fetch.
ALTER TABLE news_items ADD COLUMN version_seen_at TEXT;
