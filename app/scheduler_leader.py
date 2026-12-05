"""Ensure background schedulers run in only one Gunicorn worker per instance.

The lock descriptor stays open for the process lifetime. When the leader exits,
OS releases the lock and another worker can become the scheduler leader.
"""
import os


def acquire_scheduler_leadership(app):
    existing = app.extensions.get("scheduler_leader_lock")
    if existing is not None:
        return True

    lock_dir = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else app.instance_path
    os.makedirs(lock_dir, exist_ok=True)
    lock_path = os.path.join(lock_dir, "botyzahubicku-scheduler-leader.lock")
    handle = open(lock_path, "a+")

    try:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except ImportError:
        # On platforms without flock, keep the previous single-process behavior.
        handle.close()
        return True
    except BlockingIOError:
        handle.close()
        app.logger.info("Background schedulers already run in another worker.")
        return False

    app.extensions["scheduler_leader_lock"] = handle
    app.logger.info("This worker owns the background scheduler lock.")
    return True
