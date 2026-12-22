from pathlib import Path

import pytest

from patchsmith_plugin.tools import Jail, Session, clip


@pytest.mark.parametrize("path", ["../outside", ".git/config", "node_modules/a", ".ship/a",
                                  ".patchsmith/a", "test_app.py", "src/x.spec.tsx",
                                  "lib/tests/helper.py", "x/__tests__/fixture.json",
                                  "app_test.py", "Conftest.py", "service_test.go",
                                  "src/range.test.mjs", "test/fixture.json"])
def test_refused_write(repo, path):
    with pytest.raises(Jail):
        Session(repo, "").write_file(path, "bad")


def test_absolute_outside(repo):
    with pytest.raises(Jail):
        Session(repo, "").read_file(str(repo.parent / "outside"))


def test_source_files_with_test_in_name_are_writable(repo):
    session = Session(repo, "")
    for name in ("src/contest.py", "src/testament.py", "src/testing/helper.py"):
        session.write_file(name, "source")
    assert session.test_snapshot().keys() == {"test_app.py"}


def test_symlink_escape_and_test_alias(repo):
    outside = repo.parent / "outside"
    outside.write_text("outside")
    try:
        (repo / "alias").symlink_to(outside)
        (repo / "test-alias").symlink_to(repo / "test_app.py")
    except OSError as exc:
        pytest.skip(f"Symbolic links unavailable: {exc}")
    session = Session(repo, "")
    with pytest.raises(Jail):
        session.read_file("alias")
    with pytest.raises(Jail):
        session.write_file("alias", "bad")
    with pytest.raises(Jail):
        session.write_file("test-alias", "bad")
    assert outside.read_text() == "outside"


def test_clip(repo):
    value = "first" + "x" * 12000 + "last"
    assert len(clip(value)) == 6000
    assert clip(value).startswith("first") and clip(value).endswith("last")
    (repo / "long.txt").write_text(value)
    assert len(Session(repo, "").read_file("long.txt")) == 6000


def test_glob_and_grep_respect_git_visibility(repo):
    (repo / ".gitignore").write_text("ignored.txt\n")
    for name in ("visible.txt", "ignored.txt", ".patchsmith/run.jsonl"):
        file = repo / name
        file.parent.mkdir(exist_ok=True)
        file.write_text("needle")
    session = Session(repo, "")
    assert session.glob("*.txt") == "visible.txt"
    assert session.glob("**/*.txt") == "visible.txt"
    assert session.glob(session.root.as_posix() + "/**/*.txt") == "visible.txt"
    assert session.glob("./*.txt") == "visible.txt"
    assert session.grep("needle") == "visible.txt:1:needle"


def test_crlf_edit_and_exact_rollback(repo):
    path = repo / "app.py"
    original = b"# User change\r\nvalue = 1\r\n"
    path.write_bytes(original)
    session = Session(repo, "")
    session.edit_file("app.py", "value = 1\n", "value = 2\n")
    assert path.read_bytes() == b"# User change\r\nvalue = 2\r\n"
    session.write_file("new/folder/file.py", "hello")
    assert session.rollback() == []
    assert path.read_bytes() == original
    assert not (repo / "new").exists()


def test_concurrent_edit_preserved(repo):
    session = Session(repo, "")
    session.write_file("app.py", "value = 2\n")
    (repo / "app.py").write_text("external")
    assert session.rollback()
    assert (repo / "app.py").read_text() == "external"


def edit_error(session, old, new):
    with pytest.raises(ValueError) as caught:
        session.edit_file("app.py", old, new)
    return str(caught.value)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_failed_edit_names_earlier_replacement_and_shows_current_lines(repo, newline):
    body = "def first():\n    value = 1\n    return value\n\n\ndef second():\n    return 2\n"
    (repo / "app.py").write_bytes(body.replace("\n", newline).encode())
    session = Session(repo, "")
    old = "    value = 1\n    return value\n"
    session.edit_file("app.py", old, "    value = 10\n    return value\n")
    before = (repo / "app.py").read_bytes()
    again = edit_error(session, old, "    value = 10\n    return value\n")
    assert "found 0" in again and "already in the file" in again and "2\t    value = 10" in again
    stale = edit_error(session, old, "    value = 30\n    return value\n")
    assert "earlier edit already replaced" in stale and "2\t    value = 10" in stale
    assert (repo / "app.py").read_bytes() == before


def test_failed_edit_shows_nearest_lines_or_asks_for_a_read(repo):
    (repo / "app.py").write_text("x = 1\n" * 300 + "def target(a):\n    result = a + 1\n    return result\n")
    session = Session(repo, "")
    near = edit_error(session, "def target(a):\n    result = a + 2\n    return result\n", "pass\n")
    assert "not in the file" in near and "302\t    result = a + 1" in near and len(near) <= 4100
    assert "read_file" in edit_error(session, "nothing_like_this()\n", "pass\n")
    many = edit_error(session, "x = 1\n", "x = 2\n")
    assert "found 300" in many and "lines 1, 2, 3" in many


def test_failed_edit_handles_empty_old_and_empty_file(repo):
    (repo / "app.py").write_text("")
    session = Session(repo, "")
    assert edit_error(session, "", "x") == "old must occur exactly once (found 1)."
    assert "not in the file" in edit_error(session, "value = 1\n", "")
