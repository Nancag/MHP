"""Additive Qwen schema. Called by init_db; importing this module performs no IO."""
def create_tables(con):
    con.executescript("""
    CREATE TABLE IF NOT EXISTS qwen_jobs (
        generation_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        request_key TEXT NOT NULL,
        payload_hash TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        endpoint TEXT NOT NULL,
        model TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN
            ('queued','submitting','generating','downloading','completed','failed','review')),
        upstream_task_id TEXT,
        upstream_request_id TEXT,
        error TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        resumes INTEGER NOT NULL DEFAULT 0,
        next_run REAL NOT NULL DEFAULT 0,
        lease_until REAL NOT NULL DEFAULT 0,
        lease_owner TEXT,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        submitted_at REAL,
        UNIQUE(user_id,request_key)
    );
    CREATE INDEX IF NOT EXISTS idx_qwen_due ON qwen_jobs(state,next_run,lease_until);
    """)
