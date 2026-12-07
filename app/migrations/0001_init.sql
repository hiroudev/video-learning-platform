-- Initial schema. Text columns ending in _ja / _zh hold Japanese / Simplified Chinese.
-- Times are ISO 8601 UTC strings unless the name ends in _ms (epoch milliseconds).

CREATE TABLE series (
    id            TEXT PRIMARY KEY,           -- short lowercase id, e.g. "security-basics"
    project       TEXT NOT NULL DEFAULT '',   -- origin project label
    title_ja      TEXT NOT NULL,
    title_zh      TEXT NOT NULL DEFAULT '',
    summary_ja    TEXT NOT NULL DEFAULT '',
    summary_zh    TEXT NOT NULL DEFAULT '',
    audience_ja   TEXT NOT NULL DEFAULT '',
    audience_zh   TEXT NOT NULL DEFAULT '',
    total_episodes INTEGER,                   -- planned number of episodes, may be larger than ingested
    sort_order    INTEGER NOT NULL DEFAULT 0,
    is_published  INTEGER NOT NULL DEFAULT 0,
    -- which fields were edited in the admin UI (JSON list); ingest leaves them alone
    locked_fields TEXT NOT NULL DEFAULT '[]',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    updated_by    TEXT NOT NULL DEFAULT ''
);

CREATE TABLE video (
    id            TEXT PRIMARY KEY,           -- manifest video.id
    series_id     TEXT REFERENCES series(id) ON DELETE SET NULL,
    episode_no    INTEGER,
    project       TEXT NOT NULL DEFAULT '',
    title_ja      TEXT NOT NULL,
    title_zh      TEXT NOT NULL DEFAULT '',
    subtitle_ja   TEXT NOT NULL DEFAULT '',   -- episode theme (副題)
    subtitle_zh   TEXT NOT NULL DEFAULT '',
    summary_ja    TEXT NOT NULL DEFAULT '',
    summary_zh    TEXT NOT NULL DEFAULT '',
    audience_ja   TEXT NOT NULL DEFAULT '',
    audience_zh   TEXT NOT NULL DEFAULT '',
    notices_ja    TEXT NOT NULL DEFAULT '[]', -- JSON list of strings
    notices_zh    TEXT NOT NULL DEFAULT '[]',
    sources       TEXT NOT NULL DEFAULT '[]', -- JSON list of {title, url, date}
    language      TEXT NOT NULL DEFAULT 'ja-JP',
    subtitle_kind TEXT NOT NULL DEFAULT 'speech' CHECK (subtitle_kind IN ('speech', 'telop')),
    duration      REAL NOT NULL,              -- seconds, of the current build
    build_id      TEXT NOT NULL,              -- current build
    bundle_rev    INTEGER NOT NULL,           -- last ingested bundle revision
    media_dir     TEXT NOT NULL,              -- folder of the current version, relative to MEDIA_ROOT
    zh_status     TEXT NOT NULL DEFAULT 'none' CHECK (zh_status IN ('none', 'machine', 'reviewed')),
    has_transcript INTEGER NOT NULL DEFAULT 0, -- 1 when spoken text (transcript or speech subtitles) exists
    has_poster    INTEGER NOT NULL DEFAULT 0,
    sort_order    INTEGER NOT NULL DEFAULT 0,
    is_published  INTEGER NOT NULL DEFAULT 0,
    locked_fields TEXT NOT NULL DEFAULT '[]',
    ingested_at   TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    updated_by    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX video_series ON video(series_id, episode_no);

CREATE TABLE chapter (
    video_id  TEXT NOT NULL REFERENCES video(id) ON DELETE CASCADE,
    idx       INTEGER NOT NULL,
    key       TEXT NOT NULL,                  -- chapter id from publish.json
    start     REAL NOT NULL,
    title_ja  TEXT NOT NULL,
    title_zh  TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (video_id, idx)
);

-- Subtitle / transcript text, one row per cue. Used for the transcript tab and search.
CREATE TABLE cue (
    video_id  TEXT NOT NULL REFERENCES video(id) ON DELETE CASCADE,
    lang      TEXT NOT NULL,                  -- 'ja' or 'zh-CN'
    idx       INTEGER NOT NULL,
    segment   TEXT NOT NULL DEFAULT '',       -- manifest segment id
    start     REAL NOT NULL,
    end       REAL NOT NULL,
    text      TEXT NOT NULL,
    PRIMARY KEY (video_id, lang, idx)
);

-- Subtitle files (WebVTT) per language, generated at ingest into the build folder.
CREATE TABLE subtitle_track (
    video_id   TEXT NOT NULL REFERENCES video(id) ON DELETE CASCADE,
    lang       TEXT NOT NULL,                 -- 'ja' or 'zh-CN'
    rel_path   TEXT NOT NULL,                 -- relative to MEDIA_ROOT
    machine_translated INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (video_id, lang)
);

-- Supplementary HTML materials attached to a video or a series.
CREATE TABLE material (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_type  TEXT NOT NULL CHECK (owner_type IN ('video', 'series')),
    owner_id    TEXT NOT NULL,
    title_ja    TEXT NOT NULL,
    title_zh    TEXT NOT NULL DEFAULT '',
    sort_order  INTEGER NOT NULL DEFAULT 0,
    is_published INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    updated_by  TEXT NOT NULL DEFAULT ''
);
CREATE INDEX material_owner ON material(owner_type, owner_id);

CREATE TABLE material_file (
    material_id INTEGER NOT NULL REFERENCES material(id) ON DELETE CASCADE,
    lang        TEXT NOT NULL,                -- 'ja' or 'zh-CN'
    rel_path    TEXT NOT NULL,
    sha256      TEXT NOT NULL,
    size        INTEGER NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (material_id, lang)
);

CREATE TABLE learner (
    id            TEXT PRIMARY KEY,           -- normalized learner id (e.g. employee number)
    display_name  TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL
);

CREATE TABLE progress (
    learner_id    TEXT NOT NULL REFERENCES learner(id) ON DELETE CASCADE,
    video_id      TEXT NOT NULL REFERENCES video(id) ON DELETE CASCADE,
    build_id      TEXT NOT NULL,              -- build the position / played ranges refer to
    position      REAL NOT NULL DEFAULT 0,
    played        TEXT NOT NULL DEFAULT '[]', -- JSON list of [start, end] seconds, merged
    played_seconds REAL NOT NULL DEFAULT 0,
    completed_at  TEXT,                       -- stays set after completion
    completed_build_id TEXT,
    client_ts_ms  INTEGER NOT NULL DEFAULT 0, -- newest client timestamp wins for position
    started_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (learner_id, video_id)
);
CREATE INDEX progress_video ON progress(video_id);

CREATE TABLE ingest_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    bundle_path TEXT NOT NULL,
    video_id    TEXT,
    build_id    TEXT,
    bundle_rev  INTEGER,
    status      TEXT NOT NULL CHECK (status IN ('running', 'ok', 'skipped', 'error')),
    message     TEXT NOT NULL DEFAULT ''
);
