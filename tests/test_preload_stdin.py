"""Git discovery must not inherit the MCP reader's busy stdin pipe."""
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("helper", ["_file_listing", "_preload_v5"])
def test_preload_with_busy_stdin(repo, helper):
    code = r"""
import importlib.util
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

root = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location(
    "patchsmith_plugin", root / "__init__.py", submodule_search_locations=[str(root)])
package = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = package
spec.loader.exec_module(package)
from patchsmith_plugin.loop import _file_listing, _preload_v5

reading = threading.Event()
def reader():
    reading.set()
    sys.stdin.buffer.read(1)
threading.Thread(target=reader, daemon=True).start()
assert reading.wait(1)
time.sleep(0.1)  # Let the reader acquire the buffered stdin lock.
checkout = Path(sys.argv[2])
started = time.monotonic()
if sys.argv[3] == "_file_listing":
    output = _file_listing(checkout)
else:
    session = SimpleNamespace(root=checkout, green=True,
                              run_tests=lambda: "test_app.py:1: AssertionError")
    output = _preload_v5(session)
assert time.monotonic() - started < 5
assert output and "app.py" in output, repr(output)
if sys.argv[3] == "_preload_v5":
    assert "value = 1" in output and "AssertionError" in output, output
print("finished", flush=True)
# The deliberately blocked daemon reader must not enter interpreter shutdown.
os._exit(0)
"""
    child = subprocess.Popen(
        [sys.executable, "-B", "-c", code, str(Path(__file__).resolve().parents[1]),
         str(repo), helper], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True)
    try:
        # Keep stdin open: communicate() would close it and hide the regression.
        assert child.wait(timeout=5) == 0, child.stderr.read()
        assert child.stdout.read().strip() == "finished"
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
        child.stdin.close()
        child.stdout.close()
        child.stderr.close()
