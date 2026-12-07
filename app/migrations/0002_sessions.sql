-- Fixes after the first review: server-side sessions, reset generations, retired media.
-- Migrations that have shipped are never edited; changes go into a new file like this one.

-- video.mp4 of the current build (same build_id => same file). Empty for videos ingested
-- before this migration: the next ingest of such a video fills it in.
ALTER TABLE video ADD COLUMN video_sha256 TEXT NOT NULL DEFAULT '';

-- bumped on progress reset; players opened before it must reload
ALTER TABLE learner ADD COLUMN reset_gen INTEGER NOT NULL DEFAULT 0;

-- Browser sessions. The cookie carries only the random id; who the learner is and whether
-- the admin is signed in live here, so a delayed response cannot bring back an old state.
CREATE TABLE web_session (
    id            TEXT PRIMARY KEY,
    learner_id    TEXT,
    learner_name  TEXT NOT NULL DEFAULT '',
    gen           TEXT NOT NULL,              -- changes on every learner switch
    admin_until   REAL NOT NULL DEFAULT 0,
    editor        TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    seen_at       TEXT NOT NULL
);
CREATE INDEX web_session_seen ON web_session(seen_at);

-- Media folders of replaced versions, kept for a while so open players keep working.
CREATE TABLE retired_media (
    rel_path    TEXT PRIMARY KEY,
    video_id    TEXT NOT NULL,
    retired_at  REAL NOT NULL
);
