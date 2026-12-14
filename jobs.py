"""Bounded process-local background jobs for slow local model calls."""

from collections import OrderedDict, deque
import json
from threading import Lock, Thread, local
from uuid import uuid4

JOBS = OrderedDict()
QUEUE = deque()
LOCK = Lock()
LIMIT = 50
MAX_PENDING = 10
WORKER = False
CURRENT = local()


def cancelled(final=False):
    job_id = getattr(CURRENT, "job_id", None)
    if job_id is None:
        return False
    with LOCK:
        job = JOBS[job_id]
        if final and job["status"] == "running":
            job["status"] = "finishing"
        return job["status"] == "cancelling"


def cancel_task(args, **kwargs):
    job_id = args.get("job_id") if isinstance(args, dict) else None
    with LOCK:
        job = JOBS.get(job_id) if isinstance(job_id, str) else None
        if job is None:
            return json.dumps({"status": "error", "reason": "unknown_job"})
        if job["status"] == "queued":
            entry = next(item for item in QUEUE if item[0] == job_id)
            QUEUE.remove(entry)
            job.update(status="cancelled", position=None)
        elif job["status"] == "running":
            job["status"] = "cancelling"
        return json.dumps(job)


def start(args, handler):
    global WORKER
    values = dict(args)
    values.pop("background", None)
    with LOCK:
        if len(QUEUE) >= MAX_PENDING:
            return {"status": "error", "reason": "queue_full", "note": "The local task queue is full."}
        while len(JOBS) >= LIMIT:
            oldest = next(key for key, job in JOBS.items() if job["status"] in {"completed", "cancelled"})
            del JOBS[oldest]
        job_id = uuid4().hex
        JOBS[job_id] = {"status": "queued", "job_id": job_id, "position": len(QUEUE) + int(WORKER)}
        QUEUE.append((job_id, values, handler))
        launch = not WORKER
        if launch:
            WORKER = True

    def work():
        global WORKER
        while True:
            with LOCK:
                if not QUEUE:
                    WORKER = False
                    return
                current, submitted, action = QUEUE.popleft()
                JOBS[current] = {"status": "running", "job_id": current}
            CURRENT.job_id = current
            try:
                result = json.loads(action(submitted))
            except Exception as exc:
                result = {"status": "error", "reason": "execution_error", "note": str(exc)}
            finally:
                del CURRENT.job_id
            with LOCK:
                if JOBS[current]["status"] == "cancelling":
                    JOBS[current] = {"status": "cancelled", "job_id": current}
                else:
                    JOBS[current] = {"status": "completed", "job_id": current, "result": result}

    if launch:
        try:
            Thread(target=work, name="patchsmith-queue", daemon=True).start()
        except Exception as exc:
            with LOCK:
                for pending, _, _ in QUEUE:
                    JOBS[pending] = {"status": "completed", "job_id": pending,
                                     "result": {"status": "error", "reason": "job_start_failed"}}
                QUEUE.clear()
                JOBS.pop(job_id, None)
                WORKER = False
            return {"status": "error", "reason": "job_start_failed", "note": str(exc)}
    return {"status": "queued" if not launch else "running", "job_id": job_id,
            "note": "Poll task_status in this process. Queue and handles expire on restart; keep the host open."}


def task_status(args, **kwargs):
    try:
        job_id = args.get("job_id")
        if not isinstance(job_id, str) or len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
            raise ValueError("job_id must be the exact identifier returned by implement_task.")
        with LOCK:
            result = JOBS.get(job_id)
            if result is None:
                return json.dumps({"status": "error", "reason": "unknown_job", "note": "Unknown or expired job in this Hermes process."})
            return json.dumps(result)
    except Exception as exc:
        return json.dumps({"status": "error", "reason": "invalid_input", "note": str(exc)})
