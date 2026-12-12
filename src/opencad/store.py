"""Local transactional revision store. Project identifiers never become paths."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from .ir import Plan


def project_id(value):
    if not isinstance(value, str) or not re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,47}", value):
        raise ValueError("invalid project/snapshot identifier")
    return value


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def storage_root(root=None):
    return Path(root or os.getenv("OPENCAD_HOME") or Path.home() / ".opencad").expanduser().absolute()


class Store:
    def __init__(self, root=None):
        self.root = storage_root(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = self.root / "projects.db"
        if self.root.is_symlink() or self.path.is_symlink():
            raise ValueError("unsafe project store")
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS revisions (
              id INTEGER PRIMARY KEY, project TEXT NOT NULL, parent INTEGER, digest TEXT NOT NULL,
              plan TEXT NOT NULL, report TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE INDEX IF NOT EXISTS project_history ON revisions(project,id);
            CREATE TABLE IF NOT EXISTS heads (project TEXT PRIMARY KEY, rev INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS snapshots (project TEXT, name TEXT, rev INTEGER, PRIMARY KEY(project,name));
            CREATE TABLE IF NOT EXISTS requests (project TEXT, token TEXT, rev INTEGER, PRIMARY KEY(project,token));
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def head(self, project):
        with self.db() as db:
            row = db.execute("SELECT rev FROM heads WHERE project=?", (project_id(project),)).fetchone()
            return row[0] if row else None

    def read(self, project, revision=None):
        project_id(project)
        with self.db() as db:
            row = db.execute(
                "SELECT * FROM revisions WHERE project=? AND id=?",
                (project, self.head(project) if revision is None else revision),
            ).fetchone()
            if not row:
                raise ValueError("no such project revision")
            return dict(row) | dict(plan=json.loads(row["plan"]), report=json.loads(row["report"]))

    def history(self, project):
        with self.db() as db:
            return dict(
                head=self.head(project),
                revisions=[
                    dict(r)
                    for r in db.execute(
                        "SELECT id,parent,digest,created FROM revisions WHERE project=? ORDER BY id DESC LIMIT 500",
                        (project,),
                    )
                ],
                snapshots=dict(db.execute("SELECT name,rev FROM snapshots WHERE project=?", (project,))),
            )

    def move(self, project, action, name=None, revision=None):
        project_id(project)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.read(project)
            if action == "snapshot":
                db.execute(
                    "INSERT INTO snapshots VALUES(?,?,?)", (project, project_id(name), current["id"])
                )
                return dict(snapshot=name, revision=current["id"])
            if action == "undo":
                revision = current["parent"]
            elif action == "restore":
                if name:
                    row = db.execute(
                        "SELECT rev FROM snapshots WHERE project=? AND name=?",
                        (project, project_id(name)),
                    ).fetchone()
                    revision = row[0] if row else None
            else:
                raise ValueError("unknown history command")
            if revision is None:
                raise ValueError("no such revision or snapshot")
            self.read(project, revision)
            db.execute("UPDATE heads SET rev=? WHERE project=?", (revision, project))
            return dict(revision=revision)

    def execute(self, project, plan: Plan, token=None, expected=None, progress=None, create=False):
        from .engine import build

        head = self.head(project)
        encoded = canonical(plan.model_dump(mode="json"))
        digest = hashlib.sha256(encoded.encode()).hexdigest()

        def replay(db):
            if token is None:
                return
            if not re.fullmatch("[a-zA-Z0-9_-]{1,100}", token):
                raise ValueError("invalid request id")
            row = db.execute(
                "SELECT rev FROM requests WHERE project=? AND token=?", (project, token)
            ).fetchone()
            if row:
                old = self.read(project, row[0])
                if old["digest"] != digest:
                    raise ValueError("idempotency key reused for different plan")
                return old | {"replayed": True}

        with self.db() as db:
            old = replay(db)
            if old:
                return old
        if create and head is not None:
            raise ValueError("project already exists")
        if expected is not None and expected != head:
            raise ValueError("stale project revision")
        result = build(plan, progress)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            old = replay(db)
            if old:
                return old
            if self.head(project) != head:
                raise ValueError("concurrent update, reload project")
            row = db.execute(
                "INSERT INTO revisions(project,parent,digest,plan,report) VALUES(?,?,?,?,?)",
                (project, head, digest, encoded, canonical(result.report)),
            )
            revision = row.lastrowid
            db.execute("INSERT OR REPLACE INTO heads VALUES(?,?)", (project, revision))
            if token:
                db.execute("INSERT INTO requests VALUES(?,?,?)", (project, token, revision))
        return self.read(project, revision) | {"replayed": False}

    @contextmanager
    def staging(self):
        tag = os.getenv("_OPENCAD_STAGE_TAG", uuid.uuid4().hex)
        if not re.fullmatch("[0-9a-f]{32}", tag):
            raise ValueError("invalid staging tag")
        staging = self.root / (".stage-" + tag)
        staging.mkdir(mode=0o700)
        final = self.root / uuid.uuid4().hex
        try:
            yield staging, final
            staging.rename(final)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
