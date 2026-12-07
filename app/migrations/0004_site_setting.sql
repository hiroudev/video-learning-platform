-- Service name, taglines and icon, set from the admin pages.
-- A missing key falls back to the defaults (SITE_NAME and the translations).
CREATE TABLE site_setting (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_by TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL
);
