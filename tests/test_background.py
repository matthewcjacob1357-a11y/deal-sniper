"""Background threads must run in the process that serves pages, also when gunicorn preloads the app (as Render does)."""
import os, socket, subprocess, sys, time, urllib.request
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = '''
import threading
import app
from flask import jsonify
@app.app.get("/_threads")
def _threads():
    return jsonify(sorted(t.name for t in threading.enumerate()))
app = app.app
'''


@pytest.mark.parametrize("args", ["", "--preload"])
def test_threads_run_in_the_worker(tmp_path, args):
    pytest.importorskip("gunicorn")
    (tmp_path / "probe.py").write_text(PROBE)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "GUNICORN_CMD_ARGS": args, "DS_INLINE_POLLER": "1", "DS_DB": str(tmp_path / "t.db"), "DATABASE_URL": "",
           "DS_TRANSLATE_BACKFILL": "0", "PYTHONPATH": f"{tmp_path}{os.pathsep}{ROOT}"}
    env.pop("RENDER", None)
    p = subprocess.Popen([sys.executable, "-m", "gunicorn", "probe:app", "--workers", "1", "--threads", "2", "-b", f"127.0.0.1:{port}"],
                         cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                names = urllib.request.urlopen(f"http://127.0.0.1:{port}/_threads", timeout=5).read().decode()
                break
            except OSError:
                time.sleep(0.2)
        else:
            pytest.fail("gunicorn did not start")
        assert names.count('"availability"') == 1 and names.count('"poller"') == 1
    finally:
        p.terminate()
        p.wait(10)
