"""Application v10: durable generation commands, attempts and immutable artifacts."""


def create_generation_tasks(conn):
    conn.execute('''CREATE TABLE generation_jobs (
        job_id TEXT PRIMARY KEY,
        workspace_id TEXT NOT NULL REFERENCES workspaces(id),
        created_by TEXT NOT NULL REFERENCES users(id),
        request_id TEXT NOT NULL, request_digest TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('note','insight','single','matrix')),
        mode TEXT NOT NULL CHECK(mode IN ('local','ai')),
        command_json TEXT NOT NULL CHECK(json_valid(command_json)),
        status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','failed','cancelled','interrupted')),
        checkpoint TEXT NOT NULL CHECK(checkpoint IN ('preparing','dispatching','validating','persisting','done')),
        claim_version INTEGER NOT NULL DEFAULT 0 CHECK(claim_version>=0),
        lease_until REAL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        local_report_id TEXT REFERENCES reports(report_id),
        result_report_id TEXT REFERENCES reports(report_id),
        error_json TEXT CHECK(error_json IS NULL OR json_valid(error_json)),
        UNIQUE(workspace_id,created_by,request_id))''')
    conn.execute('''CREATE TABLE generation_attempts (
        attempt_id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES generation_jobs(job_id),
        attempt_no INTEGER NOT NULL CHECK(attempt_no>0),
        state TEXT NOT NULL CHECK(state IN ('dispatching','responded','uncertain','failed','cancelled')),
        provider TEXT, model TEXT, provider_request_id TEXT,
        usage_json TEXT CHECK(usage_json IS NULL OR json_valid(usage_json)),
        dispatched_at TEXT NOT NULL, finished_at TEXT,
        error_json TEXT CHECK(error_json IS NULL OR json_valid(error_json)),
        UNIQUE(job_id,attempt_no))''')
    conn.execute('''CREATE TABLE generation_artifacts (
        artifact_id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES generation_jobs(job_id),
        kind TEXT NOT NULL CHECK(kind IN ('input','local','candidate','result')),
        schema_version INTEGER NOT NULL, content_json TEXT NOT NULL CHECK(json_valid(content_json)),
        sha256 TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(job_id,kind))''')
    conn.execute('CREATE INDEX idx_generation_owner ON generation_jobs(workspace_id,created_by,created_at)')
    conn.execute('CREATE INDEX idx_generation_claim ON generation_jobs(status,lease_until,created_at)')
    for operation in ('UPDATE', 'DELETE'):
        conn.execute(f"CREATE TRIGGER generation_artifacts_no_{operation.lower()} BEFORE {operation} ON generation_artifacts BEGIN SELECT RAISE(ABORT,'generation artifact is immutable'); END")
    conn.execute('''CREATE TRIGGER generation_jobs_identity BEFORE UPDATE OF
        job_id,workspace_id,created_by,request_id,request_digest,kind,mode,command_json,created_at
        ON generation_jobs BEGIN SELECT RAISE(ABORT,'generation identity is immutable'); END''')
