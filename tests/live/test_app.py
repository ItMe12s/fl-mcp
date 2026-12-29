"""Starting FL Studio, with Python in its place."""

import os
import subprocess
import sys

import pytest
import win32api
import win32job

from fl_mcp.live import app

SERVER = """
import sys
from fl_mcp.live import app
app.fl_processes, app.find_fl_exe = dict, lambda: sys.executable
input()
print(app.start_fl(sys.argv[1]))
"""


@pytest.mark.skipif(not app.user32.GetShellWindow(), reason="needs a desktop")
def test_fl_does_not_join_the_job_of_the_server(tmp_path):
    fake_fl = tmp_path / "fake fl.py"
    fake_fl.write_text("import time; time.sleep(20)")
    job = win32job.CreateJobObject(None, "")
    # Not the venv's python.exe: that one starts another, which could miss the job
    server = subprocess.Popen(
        [sys._base_executable, "-c", SERVER, str(fake_fl)],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    win32job.AssignProcessToJobObject(job, int(server._handle))
    pid = int(server.communicate("\n", timeout=10)[0])
    fl = win32api.OpenProcess(0x1001, False, pid)  # query and terminate
    try:
        assert not win32job.IsProcessInJob(fl, job)
    finally:
        win32api.TerminateProcess(fl, 0)
