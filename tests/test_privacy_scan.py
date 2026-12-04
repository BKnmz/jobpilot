import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "privacy_scan", Path(__file__).resolve().parent.parent / "tools" / "privacy_scan.py")
ps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ps)


def test_clean_folder_passes(tmp_path):
    (tmp_path / ".env.example").write_text("GEMINI_API_KEY=\n")
    (tmp_path / "cv_outputs").mkdir()
    (tmp_path / "cv_outputs" / ".gitkeep").write_text("")
    (tmp_path / "a.py").write_text("print('hello')\n")
    assert ps.scan(tmp_path) == []


def test_forbidden_files_and_keys(tmp_path):
    (tmp_path / ".env").write_text("x=1")
    (tmp_path / "jobs.db").write_bytes(b"\0")
    (tmp_path / "master_cv.md").write_text("cv")
    (tmp_path / "cv_outputs").mkdir()
    (tmp_path / "cv_outputs" / "cv.docx").write_bytes(b"x")
    (tmp_path / "k.txt").write_text("key=AIza" + "a" * 35)
    (tmp_path / "s.txt").write_text("sk-ant-" + "b" * 20)
    (tmp_path / "p.txt").write_text("-----BEGIN RSA " + "PRIVATE KEY-----" + chr(10) + "A" * 64)
    # library code that only mentions the header is not a key
    (tmp_path / "lib.py").write_text("H = '-----BEGIN RSA " + "PRIVATE KEY-----'" + chr(10))
    found = " ".join(ps.scan(tmp_path))
    assert "lib" not in found
    for needle in (".env: forbidden", "jobs.db", "master_cv.md", "cv_outputs", "k.txt: Google",
                   "s.txt: Anthropic", "p.txt: private"):
        assert needle in found


def test_forbidden_terms_by_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(ps, "FORBIDDEN_TERM_HASHES", {ps._sha("zebra"), ps._sha("blue fox")})
    (tmp_path / "a.txt").write_text("A Zebra, here.")
    (tmp_path / "b.txt").write_text("the Blue  Fox")
    (tmp_path / "c.txt").write_text("blue and fox")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "d.txt").write_text("zebra")
    found = ps.scan(tmp_path)
    assert any(f.startswith("a.txt") for f in found)
    assert any(f.startswith("b.txt") for f in found)
    assert not any(f.startswith(("c.txt", ".git")) for f in found)
