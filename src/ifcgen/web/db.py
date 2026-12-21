"""SQLite storage for the delivery portal.

Everything a gate decision depends on is recorded with *who* acted and *in which role*:
brief versions (who changed which inputs), check runs (who ran them, every result),
decisions (approver, role, fingerprint, waivers), issues and comments, plus an
append-only audit log. Role permissions per gate are data, not code, so a project
can adapt them to its own appointment structure.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE,
    organisation  TEXT NOT NULL
);

-- Roles a person can hold on a project.
CREATE TABLE IF NOT EXISTS roles (
    code          TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    party         TEXT NOT NULL CHECK (party IN ('customer', 'design', 'delivery')),
    description   TEXT NOT NULL
);

-- What each role may do at each gate. action: edit | approve | waive | request_changes | comment | issue
CREATE TABLE IF NOT EXISTS gate_permissions (
    gate          TEXT NOT NULL,
    action        TEXT NOT NULL,
    role_code     TEXT NOT NULL REFERENCES roles(code),
    PRIMARY KEY (gate, action, role_code)
);

CREATE TABLE IF NOT EXISTS projects (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE,
    description   TEXT NOT NULL DEFAULT '',
    four_eyes     INTEGER NOT NULL DEFAULT 1,   -- approver may not approve inputs they changed
    created_by    INTEGER NOT NULL REFERENCES users(id),
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project_members (
    project_id    INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES users(id),
    role_code     TEXT NOT NULL REFERENCES roles(code),
    PRIMARY KEY (project_id, user_id, role_code)
);

-- Every saved brief is a new version; changed_gates records which gates' inputs it touched.
CREATE TABLE IF NOT EXISTS brief_versions (
    id            INTEGER PRIMARY KEY,
    project_id    INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    version_no    INTEGER NOT NULL,
    brief_json    TEXT NOT NULL,
    brief_hash    TEXT NOT NULL,
    changed_paths TEXT NOT NULL DEFAULT '[]',
    changed_gates TEXT NOT NULL DEFAULT '[]',
    note          TEXT NOT NULL DEFAULT '',
    created_by    INTEGER NOT NULL REFERENCES users(id),
    role_code     TEXT NOT NULL REFERENCES roles(code),
    created_at    TEXT NOT NULL,
    UNIQUE (project_id, version_no)
);

CREATE TABLE IF NOT EXISTS check_runs (
    id               INTEGER PRIMARY KEY,
    project_id       INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    brief_version_id INTEGER NOT NULL REFERENCES brief_versions(id),
    gate             TEXT NOT NULL,
    stage            TEXT NOT NULL,
    passed           INTEGER NOT NULL,          -- no unwaived blocking failure
    report_json      TEXT NOT NULL,             -- generation report (areas, counts, WWR)
    model_path       TEXT NOT NULL,             -- draft IFC reviewed at this gate
    run_by           INTEGER NOT NULL REFERENCES users(id),
    role_code        TEXT NOT NULL REFERENCES roles(code),
    run_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS check_results (
    id            INTEGER PRIMARY KEY,
    check_run_id  INTEGER NOT NULL REFERENCES check_runs(id) ON DELETE CASCADE,
    check_id      TEXT NOT NULL,
    gate          TEXT NOT NULL,
    description   TEXT NOT NULL,
    passed        INTEGER NOT NULL,
    blocking      INTEGER NOT NULL,
    waivable      INTEGER NOT NULL,
    detail        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    id               INTEGER PRIMARY KEY,
    project_id       INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    gate             TEXT NOT NULL,
    decision         TEXT NOT NULL CHECK (decision IN ('approved', 'changes_requested')),
    brief_version_id INTEGER NOT NULL REFERENCES brief_versions(id),
    check_run_id     INTEGER REFERENCES check_runs(id),
    fingerprint      TEXT NOT NULL,
    waivers_json     TEXT NOT NULL DEFAULT '[]',
    comment          TEXT NOT NULL DEFAULT '',
    decided_by       INTEGER NOT NULL REFERENCES users(id),
    role_code        TEXT NOT NULL REFERENCES roles(code),
    decided_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS issues (
    id               INTEGER PRIMARY KEY,
    project_id       INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    stage            TEXT NOT NULL,
    revision         TEXT NOT NULL,
    brief_version_id INTEGER NOT NULL REFERENCES brief_versions(id),
    file_path        TEXT NOT NULL,
    issued_by        INTEGER NOT NULL REFERENCES users(id),
    role_code        TEXT NOT NULL REFERENCES roles(code),
    issued_at        TEXT NOT NULL,
    UNIQUE (project_id, revision)
);

CREATE TABLE IF NOT EXISTS comments (
    id            INTEGER PRIMARY KEY,
    project_id    INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    gate          TEXT NOT NULL,
    element_guid  TEXT,                        -- optional: comment pinned to a model element
    text          TEXT NOT NULL,
    user_id       INTEGER NOT NULL REFERENCES users(id),
    role_code     TEXT NOT NULL REFERENCES roles(code),
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id            INTEGER PRIMARY KEY,
    project_id    INTEGER REFERENCES projects(id) ON DELETE CASCADE,
    user_id       INTEGER REFERENCES users(id),
    role_code     TEXT,
    action        TEXT NOT NULL,
    detail        TEXT NOT NULL DEFAULT '',
    at            TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_versions_project ON brief_versions(project_id, version_no);
CREATE INDEX IF NOT EXISTS ix_decisions_project ON decisions(project_id, gate, id);
CREATE INDEX IF NOT EXISTS ix_audit_project ON audit_log(project_id, id);
"""

ROLES = [
    ("CUSTOMER_REP", "Customer representative", "customer",
     "Authorised to decide for the customer: approves gates, accepts waivers, requests changes."),
    ("CUSTOMER_CONTRIBUTOR", "Customer contributor", "customer",
     "Enters the customer's requirements and project information; cannot approve."),
    ("DESIGN_LEAD", "Design lead", "design",
     "Proposes design parameters (massing, envelope, facade) and responds to change requests."),
    ("REVIEWER", "Technical reviewer", "delivery",
     "Runs checks, comments on the draft model, may send a gate back for changes."),
    ("INFO_MANAGER", "Information manager", "delivery",
     "Owns the information requirements (IDS), runs checks and issues approved stages."),
    ("OBSERVER", "Observer", "customer", "Read-only access."),
]

# gate -> action -> roles
DEFAULT_PERMISSIONS: dict[str, dict[str, list[str]]] = {
    "G0": {"edit": ["CUSTOMER_REP", "CUSTOMER_CONTRIBUTOR", "INFO_MANAGER"],
           "approve": ["CUSTOMER_REP"], "waive": ["CUSTOMER_REP"],
           "request_changes": ["CUSTOMER_REP", "REVIEWER"],
           "comment": ["CUSTOMER_REP", "CUSTOMER_CONTRIBUTOR", "DESIGN_LEAD", "REVIEWER", "INFO_MANAGER"]},
    "G1": {"edit": ["CUSTOMER_CONTRIBUTOR", "DESIGN_LEAD"],
           "approve": ["CUSTOMER_REP"], "waive": ["CUSTOMER_REP"],
           "request_changes": ["CUSTOMER_REP", "REVIEWER"],
           "comment": ["CUSTOMER_REP", "CUSTOMER_CONTRIBUTOR", "DESIGN_LEAD", "REVIEWER", "INFO_MANAGER"],
           "issue": ["INFO_MANAGER"]},
    "G2": {"edit": ["DESIGN_LEAD"],
           "approve": ["CUSTOMER_REP"], "waive": ["CUSTOMER_REP"],
           "request_changes": ["CUSTOMER_REP", "REVIEWER"],
           "comment": ["CUSTOMER_REP", "CUSTOMER_CONTRIBUTOR", "DESIGN_LEAD", "REVIEWER", "INFO_MANAGER"],
           "issue": ["INFO_MANAGER"]},
    "G3": {"edit": ["DESIGN_LEAD"],
           "approve": ["CUSTOMER_REP"], "waive": ["CUSTOMER_REP"],
           "request_changes": ["CUSTOMER_REP", "REVIEWER"],
           "comment": ["CUSTOMER_REP", "CUSTOMER_CONTRIBUTOR", "DESIGN_LEAD", "REVIEWER", "INFO_MANAGER"],
           "issue": ["INFO_MANAGER"]},
}
# Running checks is allowed for anyone on the project except observers.
RUN_CHECK_ROLES = ["CUSTOMER_REP", "CUSTOMER_CONTRIBUTOR", "DESIGN_LEAD", "REVIEWER", "INFO_MANAGER"]


def connect(path: str | Path) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.executemany("INSERT OR IGNORE INTO roles(code, name, party, description) VALUES (?,?,?,?)", ROLES)
    rows = [(g, a, r) for g, acts in DEFAULT_PERMISSIONS.items() for a, roles in acts.items() for r in roles]
    conn.executemany("INSERT OR IGNORE INTO gate_permissions(gate, action, role_code) VALUES (?,?,?)", rows)
    conn.commit()
