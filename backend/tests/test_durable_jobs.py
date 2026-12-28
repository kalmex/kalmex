import asyncio
import types


class Result:
    def __init__(self, data=None):
        self.data = data or []


class Query:
    def __init__(self, table, rows):
        self.table = table
        self.rows = rows
        self.filters = []
        self.pending = None
        self.limit_n = None

    def insert(self, row):
        self.pending = ("insert", dict(row)); return self
    def select(self, fields): return self
    def update(self, row):
        self.pending = ("update", dict(row)); return self
    def eq(self, key, value):
        self.filters.append((key, value)); return self
    def neq(self, key, value):
        self.filters.append((key, ("neq", value))); return self
    def in_(self, key, values):
        self.filters.append((key, set(values))); return self
    def order(self, *args, **kwargs): return self
    def limit(self, n): self.limit_n = n; return self

    def execute(self):
        if self.pending and self.pending[0] == "insert":
            row = self.pending[1]
            self.rows.append(row)
            return Result([row])
        selected = [r for r in self.rows if all(
            (r.get(k) != v[1] if isinstance(v, tuple) else r.get(k) in v if isinstance(v, set) else r.get(k) == v) for k, v in self.filters
        )]
        if self.pending and self.pending[0] == "update":
            for row in selected:
                row.update(self.pending[1])
        return Result(selected[:self.limit_n] if self.limit_n else selected)


class DB:
    def __init__(self): self.rows = []
    def table(self, name): return Query(name, self.rows)
    def rpc(self, name, args):
        waiting = next((r for r in self.rows if r["status"] == "waiting"), None)
        if waiting:
            waiting.update({"status": "working", "worker_id": args["p_worker_id"]})
        return types.SimpleNamespace(execute=lambda: Result([waiting] if waiting else []))


def test_a_job_is_saved_claimed_updated_and_completed(monkeypatch):
    from services import durable_jobs as jobs

    db = DB()
    monkeypatch.setattr(jobs, "get_supabase", lambda: db)

    async def run():
        job = await jobs.create("u1", kind="analysis", request="Check the order", essential=True)
        assert job["status"] == jobs.WAITING
        claimed = await jobs.claim_next("worker-a")
        assert claimed["status"] == jobs.WORKING
        await jobs.set_progress(job["id"], "worker-a", {"step": 1})
        assert db.rows[0]["progress"] == {"step": 1}
        done = await jobs.complete(job["id"], "worker-a", {"answer": "found"})
        assert done["status"] == jobs.COMPLETED
        assert done["status"] not in jobs.ACTIVE

    asyncio.run(run())
