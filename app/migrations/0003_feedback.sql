-- Learner voices, thanks reactions, improvement items and recommendations.
-- Deliverable rules v1.1: publish.json names the authors, and scene / segment ids stay the same
-- across builds, so voices and requests point at places by those ids.

-- authors: JSON [{name, role}] from publish.json. cue.scene: manifest scene id of the segment.
ALTER TABLE video ADD COLUMN authors TEXT NOT NULL DEFAULT '[]';
ALTER TABLE cue ADD COLUMN scene TEXT NOT NULL DEFAULT '';

-- An improvement item: what to change in one video, written by an admin from learner voices.
CREATE TABLE issue (
    id            INTEGER PRIMARY KEY,
    video_id      TEXT NOT NULL REFERENCES video(id) ON DELETE CASCADE,
    base_build_id TEXT NOT NULL,              -- build current when the item was made
    status        TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'requested', 'done', 'dropped')),
    note          TEXT NOT NULL DEFAULT '',   -- free text added to the prompt
    requested_at  TEXT,
    done_build_id TEXT,                       -- build in which the change was confirmed
    created_by    TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_by    TEXT NOT NULL DEFAULT '',
    updated_at    TEXT NOT NULL
);
CREATE INDEX issue_video ON issue(video_id);

-- One message from a learner about a video: about a moment while watching ('scene')
-- or a short note after finishing it ('done'). The build, time, segment and the subtitle
-- shown at that moment are kept as they were, so later builds do not change what it refers to.
CREATE TABLE feedback (
    id            INTEGER PRIMARY KEY,
    video_id      TEXT NOT NULL REFERENCES video(id) ON DELETE CASCADE,
    build_id      TEXT NOT NULL,              -- build the learner was watching
    source        TEXT NOT NULL CHECK (source IN ('scene', 'done')),
    kind          TEXT NOT NULL CHECK (kind IN ('good', 'better', 'wrong')),
    at            REAL,                       -- seconds into the video (scene feedback)
    chapter_title TEXT NOT NULL DEFAULT '',
    scene         TEXT NOT NULL DEFAULT '',   -- manifest scene id (stable across builds)
    segment       TEXT NOT NULL DEFAULT '',   -- manifest segment id of the cue shown (stable across builds)
    seg_start     REAL,                       -- time range of that cue in the build watched
    seg_end       REAL,
    lang          TEXT NOT NULL DEFAULT 'ja', -- subtitle language shown ('ja', 'zh-CN' or 'off')
    quote         TEXT NOT NULL DEFAULT '',   -- the subtitle line shown
    tags          TEXT NOT NULL DEFAULT '[]', -- JSON list of quick choices
    body          TEXT NOT NULL DEFAULT '',
    learner_id    TEXT NOT NULL,
    learner_name  TEXT NOT NULL,
    allow_public  INTEGER NOT NULL DEFAULT 0, -- the learner agreed to show it (anonymous) on the video page
    featured      INTEGER NOT NULL DEFAULT 0, -- an admin chose to show it (needs allow_public)
    status        TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'issue', 'declined', 'seen', 'done')),
    issue_id      INTEGER REFERENCES issue(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL,
    handled_by    TEXT NOT NULL DEFAULT '',
    handled_at    TEXT
);
CREATE INDEX feedback_video ON feedback(video_id, created_at);
CREATE INDEX feedback_status ON feedback(status, created_at);
CREATE INDEX feedback_learner ON feedback(learner_id, created_at);

-- Thanks reactions after finishing a video. Only positive kinds exist.
CREATE TABLE reaction (
    learner_id  TEXT NOT NULL,
    video_id    TEXT NOT NULL REFERENCES video(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL CHECK (kind IN ('helpful', 'discovery', 'usable')),
    created_at  TEXT NOT NULL,
    PRIMARY KEY (learner_id, video_id, kind)
);
CREATE INDEX reaction_video ON reaction(video_id);

-- The points of an improvement item, each with problem / change / how to check.
CREATE TABLE issue_point (
    id          INTEGER PRIMARY KEY,
    issue_id    INTEGER NOT NULL REFERENCES issue(id) ON DELETE CASCADE,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    kind        TEXT NOT NULL CHECK (kind IN ('better', 'wrong')),
    topic       TEXT NOT NULL DEFAULT 'content' CHECK (topic IN ('content', 'translation')),
    at          REAL,
    scene       TEXT NOT NULL DEFAULT '',
    segment     TEXT NOT NULL DEFAULT '',
    seg_start   REAL,
    seg_end     REAL,
    chapter_title TEXT NOT NULL DEFAULT '',
    lang        TEXT NOT NULL DEFAULT 'ja',
    quote       TEXT NOT NULL DEFAULT '',
    problem     TEXT NOT NULL DEFAULT '',
    change      TEXT NOT NULL DEFAULT '',
    check_text  TEXT NOT NULL DEFAULT '',
    feedback_ids TEXT NOT NULL DEFAULT '[]'   -- JSON list of feedback.id this point came from
);
CREATE INDEX issue_point_issue ON issue_point(issue_id, sort_order);

-- "Watch this first" picks on the top page.
CREATE TABLE recommendation (
    id           INTEGER PRIMARY KEY,
    target_type  TEXT NOT NULL CHECK (target_type IN ('video', 'series')),
    target_id    TEXT NOT NULL,
    audience_ja  TEXT NOT NULL DEFAULT '',    -- who and by when, e.g. "新入社員・着任1か月以内に"
    audience_zh  TEXT NOT NULL DEFAULT '',
    reason_ja    TEXT NOT NULL DEFAULT '',
    reason_zh    TEXT NOT NULL DEFAULT '',
    until        TEXT,                        -- last day shown (YYYY-MM-DD), NULL = no end
    sort_order   INTEGER NOT NULL DEFAULT 0,
    updated_by   TEXT NOT NULL DEFAULT '',
    updated_at   TEXT NOT NULL
);
