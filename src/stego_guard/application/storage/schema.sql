BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS analysis_jobs (
    id TEXT PRIMARY KEY NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('single', 'batch', 'network')),
    phase TEXT NOT NULL CHECK (phase IN ('analysis', 'extraction')),
    name TEXT NOT NULL,
    mode TEXT CHECK (mode IN ('standard', 'research', 'strict')),
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    state TEXT NOT NULL CHECK (state IN ('waiting','running','completed','stopped','interrupted','failed')),
    application_version TEXT NOT NULL,
    core_version TEXT NOT NULL,
    selected_count INTEGER NOT NULL CHECK (selected_count >= 0),
    elapsed_ms REAL,
    reason TEXT,
    capture_json TEXT
);
CREATE TABLE IF NOT EXISTS analysis_items (
    job_id TEXT NOT NULL REFERENCES analysis_jobs(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    name TEXT NOT NULL,
    format TEXT,
    size INTEGER,
    width INTEGER,
    height INTEGER,
    image_mode TEXT,
    state TEXT NOT NULL CHECK (state IN ('unchecked','not_selected','extraction_error','checked')),
    network_json TEXT,
    PRIMARY KEY (job_id, ordinal)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS analysis_results (
    job_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('suspicious','not_detected','insufficient_domain_support','unsupported','analysis_error')),
    model TEXT,
    elapsed_ms REAL,
    decision INTEGER CHECK (decision IN (0, 1)),
    ranking_score REAL,
    completed_at TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY (job_id, ordinal),
    FOREIGN KEY (job_id, ordinal) REFERENCES analysis_items(job_id, ordinal) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS jobs_created ON analysis_jobs(created_at, id);
CREATE INDEX IF NOT EXISTS jobs_kind_created ON analysis_jobs(kind, created_at);
CREATE INDEX IF NOT EXISTS items_format ON analysis_items(format);
CREATE INDEX IF NOT EXISTS results_model ON analysis_results(model);
CREATE INDEX IF NOT EXISTS results_status ON analysis_results(status);
PRAGMA user_version = 1;
COMMIT;
