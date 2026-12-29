"""Loaded by gunicorn from the working directory. Command line and GUNICORN_CMD_ARGS settings still apply."""


def post_worker_init(worker):
    """Background threads belong to the worker, which serves the pages (see app.start_background)."""
    import app
    app.start_background()
