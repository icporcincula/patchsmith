"""Run one owner-written pytest regression file and report whether it reproduces an issue.

  python -B regression_check.py /outside/the/checkout/test_issue.py

Run from the checkout root; its src/ directory (or the root) is importable. The file must live
outside the checkout so the coding model can neither read nor edit it.

Exit 0: at least one test ran and all passed. Exit 1: only test bodies failed. Exit 3: anything
else (collection or fixture error, skip, xfail, no tests), which is never evidence either way.
Only "REGRESSION <test>: <exception and message>" lines are printed, never test source, so an
expected signature cannot match an echoed line of code.
"""
import contextlib
import io
import os
from pathlib import Path
import sys

import pytest

INVALID = 3


class Collector:
    def __init__(self):
        self.passed, self.failed, self.invalid = 0, [], []

    def pytest_collectreport(self, report):
        if report.failed or report.skipped:
            self.invalid.append(f"collection {report.outcome}")

    def pytest_runtest_logreport(self, report):
        if hasattr(report, "wasxfail"):
            self.invalid.append("expected-failure marker")
        elif report.when == "call" and report.passed:
            self.passed += 1
        elif report.when == "call" and report.failed:
            crash = getattr(report.longrepr, "reprcrash", None)
            message = " ".join((crash.message if crash else "no message").split())[:600]
            self.failed.append(f"REGRESSION {report.nodeid.rsplit('::', 1)[-1]}: {message}")
        elif not report.passed:
            self.invalid.append(f"{report.when} {report.outcome}")


def main(argv):
    root = Path.cwd().resolve()
    if len(argv) != 1 or not Path(argv[0]).is_file():
        print("INVALID: give one existing regression file")
        return INVALID
    target = Path(argv[0]).resolve()
    if target.is_relative_to(root):
        print("INVALID: the regression file must be outside the checkout")
        return INVALID
    source = root / "src" if (root / "src").is_dir() else root
    sys.path.insert(0, str(source))
    os.environ["PYTHONPATH"] = str(source)  # for interpreters the test starts
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    os.environ.pop("PYTEST_ADDOPTS", None)
    seen = Collector()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        # An empty config beside the file keeps the checkout's pytest settings and conftest out;
        # confcutdir stops pytest from listing every parent folder, where a vanishing entry fails collection.
        code = pytest.main(["-q", "-p", "no:cacheprovider", "--noconftest", "-c", os.devnull,
                            "--rootdir", str(target.parent), "--confcutdir", str(target.parent), str(target)], plugins=[seen])
    for line in seen.failed:
        print(line)
    if seen.invalid or not (seen.passed or seen.failed) or code not in (0, 1):
        print("INVALID: " + "; ".join(sorted(set(seen.invalid)) or ["no usable test result"]))
        return INVALID
    return 1 if seen.failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
