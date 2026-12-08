"""Tests for the simpler-setup work: CV upload, setup checklist, per-task models, model fallback."""
import io
import shutil

import pytest
from docx import Document

from jobpilot import cv_import, db, llm, paths
from jobpilot.ui import common


# --- cv_import -------------------------------------------------------------------

def _docx_bytes() -> bytes:
    doc = Document()
    doc.add_heading("Professional Summary", level=1)
    doc.add_paragraph("Logistics analyst with SAP experience.")
    doc.add_paragraph("")
    doc.add_heading("Skills", level=2)
    doc.add_paragraph("SQL, Power BI")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_extract_docx_marks_headings():
    text = cv_import.extract_text("cv.docx", _docx_bytes())
    lines = text.splitlines()
    assert "## Professional Summary" in lines and "## Skills" in lines
    assert "Logistics analyst with SAP experience." in lines


def test_extract_text_and_markdown():
    assert cv_import.extract_text("cv.md", "# Jane\n\nMünchen".encode("utf-8")) == "# Jane\n\nMünchen"
    assert cv_import.extract_text("CV.TXT", b"\xef\xbb\xbfHello") == "Hello"


def _pdf_bytes(line: str) -> bytes:
    """A one-page PDF built by hand, so the test needs no PDF-writing library."""
    stream = f"BT /F1 14 Tf 72 720 Td ({line}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)


def test_extract_pdf():
    text = cv_import.extract_text("cv.pdf", _pdf_bytes("Supply chain analyst with SAP"))
    assert "Supply chain analyst with SAP" in text


@pytest.mark.parametrize("name,data", [
    ("cv.txt", b"   \n "), ("cv.md", b""), ("cv.docx", b"not a zip"), ("cv.pdf", b"not a pdf"),
    ("cv.txt", b"\xff\xfe\x00bad"), ("cv.exe", b"x"),
])
def test_extract_rejects_empty_or_unreadable(name, data):
    with pytest.raises(cv_import.CVImportError):
        cv_import.extract_text(name, data)


# --- saving the master CV ----------------------------------------------------------

def test_two_uploads_keep_both_originals():
    paths.DEFAULT_MASTER_CV.write_text("first original", encoding="utf-8")
    cv_import.save_master_cv("second")
    cv_import.save_master_cv("third")
    backups = sorted((paths.CV_OUT_DIR / "backups").glob("master_cv-*.md"))
    assert sorted(b.read_text(encoding="utf-8").strip() for b in backups) == ["first original", "second"]
    assert paths.DEFAULT_MASTER_CV.read_text(encoding="utf-8").strip() == "third"
    assert db.get_cv_path() == str(paths.DEFAULT_MASTER_CV)
    assert not list(paths.HOME.glob("*.backup.md"))             # nothing outside the ignored folder


def test_upload_backs_up_a_cv_kept_elsewhere_too(tmp_path):
    elsewhere = tmp_path / "my_cv.md"
    elsewhere.write_text("kept elsewhere", encoding="utf-8")
    paths.DEFAULT_MASTER_CV.write_text("old default", encoding="utf-8")
    db.set_setting("master_cv_path", str(elsewhere))
    cv_import.save_master_cv("new")
    saved = sorted(b.read_text(encoding="utf-8") for b in (paths.CV_OUT_DIR / "backups").glob("*.md"))
    assert saved == ["kept elsewhere", "old default"]
    assert elsewhere.read_text(encoding="utf-8") == "kept elsewhere"


# --- setup checklist ---------------------------------------------------------------

def _status() -> dict:
    return {i["key"]: i for i in common.setup_status()}


def test_setup_status_all_missing_on_fresh_home(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setattr(paths, "ENV_PATH", paths.HOME / "none.env")
    db.set_setting("llm_provider", "gemini")
    status = _status()
    assert not any(i["ok"] for i in status.values())
    assert "1 Setup" in status["ai_key"]["text"] and "2 Searches" in status["search"]["text"]


def test_setup_status_sample_cv_does_not_count(fake_llm, profiles):
    shutil.copy(paths.SAMPLE_CV, paths.DEFAULT_MASTER_CV)
    status = _status()
    assert status["ai_key"]["ok"] and status["role_profile"]["ok"]
    assert not status["master_cv"]["ok"] and "sample" in status["master_cv"]["text"]
    assert not status["search"]["ok"]
    paths.DEFAULT_MASTER_CV.write_text("# Jane Doe\n\nMy own CV", encoding="utf-8")
    db.insert_search("linkedin", profiles[0]["id"], "https://example.com/s", "Mine", "en")
    status = _status()
    assert all(i["ok"] for i in status.values())


# --- models ------------------------------------------------------------------------

MODELS = ["gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.1-flash-lite",
          "gemini-3.9-flash-lite-preview", "gemini-3.1-flash-image"]


def test_pick_gemini_default_per_task():
    assert llm.pick_gemini_default(MODELS, "score") == "gemini-3.5-flash-lite"
    assert llm.pick_gemini_default(MODELS, "write") == "gemini-3.8-flash"
    assert llm.pick_gemini_default(MODELS) == "gemini-3.8-flash"
    assert llm.pick_gemini_default(["gemini-2.5-flash"], "score") == "gemini-2.5-flash"   # no lite model
    assert llm.pick_gemini_default([], "score") == "gemini-2.5-flash"


def test_generate_falls_back_to_recommended_model(fake_llm, monkeypatch):
    used = []

    def fake_generate(prompt, *, model, system=None, want_json=False, max_tokens=None):
        used.append(model)
        if model == "retired-model":
            raise RuntimeError("404 NOT_FOUND: model is not found")
        return "answer"

    monkeypatch.setattr(fake_llm, "generate", fake_generate)
    db.set_setting("model_write_fake", "retired-model")
    assert llm.generate("hi") == "answer"
    assert used == ["retired-model", "fake-1"]


def test_generate_falls_back_after_quota_retries(fake_llm, monkeypatch):
    used = []

    def fake_generate(prompt, *, model, system=None, want_json=False, max_tokens=None):
        used.append(model)
        if model == "tiny-quota":
            raise RuntimeError("429 RESOURCE_EXHAUSTED quota")
        return "answer"

    monkeypatch.setattr(fake_llm, "generate", fake_generate)
    monkeypatch.setattr(llm, "RETRY_DELAY", 0)
    db.set_setting("model_score_fake", "tiny-quota")
    assert llm.generate("hi", task="score") == "answer"
    assert used == ["tiny-quota"] * 3 + ["fake-1"]


class _StatusError(Exception):
    def __init__(self, code, status, message):
        super().__init__(message)
        self.code, self.status = code, status


def test_model_unavailable_uses_status_code_not_loose_text():
    assert llm._is_model_unavailable(_StatusError(404, "NOT_FOUND", "gone"))
    assert llm._is_model_unavailable(RuntimeError("404 NOT_FOUND. models/x is not found for API version v1"))
    assert not llm._is_model_unavailable(_StatusError(400, "INVALID_ARGUMENT", "bad request"))
    assert not llm._is_model_unavailable(RuntimeError("found 404 items; user not found in list"))


def test_failed_fallback_reports_both_models(fake_llm, monkeypatch):
    def fake_generate(prompt, *, model, system=None, want_json=False, max_tokens=None):
        raise _StatusError(404, "NOT_FOUND", f"{model} is gone") if model == "old" else RuntimeError("fallback broke")

    monkeypatch.setattr(fake_llm, "generate", fake_generate)
    db.set_setting("model_write_fake", "old")
    with pytest.raises(llm.LLMError) as err:
        llm.generate("hi")
    text = str(err.value)
    assert "'old'" in text and "old is gone" in text and "'fake-1'" in text and "fallback broke" in text


def test_generate_no_fallback_for_other_errors_or_same_model(fake_llm, monkeypatch):
    used = []

    def failing(prompt, *, model, system=None, want_json=False, max_tokens=None):
        used.append(model)
        raise RuntimeError("404 not found")

    monkeypatch.setattr(fake_llm, "generate", failing)
    with pytest.raises(llm.LLMError):               # chosen model is already the recommended one
        llm.generate("hi")
    assert used == ["fake-1"]

    used.clear()
    db.set_setting("model_write_fake", "other")
    monkeypatch.setattr(fake_llm, "generate", lambda *a, model, **k: (used.append(model), 1 / 0)[1])
    with pytest.raises(llm.LLMError):               # not an availability or quota problem
        llm.generate("hi")
    assert used == ["other"]


def test_errors_never_show_the_api_key(fake_llm, monkeypatch):
    def fake_generate(prompt, *, model, system=None, want_json=False, max_tokens=None):
        raise RuntimeError("403 denied for key test-key")

    monkeypatch.setattr(fake_llm, "generate", fake_generate)
    assert all("test-key" not in err and "***" in err for _, _, err in llm.check_models())
    with pytest.raises(llm.LLMError) as err:
        llm.generate("hi")
    assert "test-key" not in str(err.value)


def test_check_models_reports_each_task(fake_llm, monkeypatch):
    def fake_generate(prompt, *, model, system=None, want_json=False, max_tokens=None):
        if model == "bad":
            raise RuntimeError("403 denied")
        return "ok"

    monkeypatch.setattr(fake_llm, "generate", fake_generate)
    db.set_setting("model_score_fake", "bad")
    results = {task: (model, err) for task, model, err in llm.check_models()}
    assert results["write"] == ("fake-1", "")
    assert results["score"][0] == "bad" and "403" in results["score"][1]


# --- stepper, logo, folders ---------------------------------------------------------

def _states(status_ok: dict, counts: dict) -> dict:
    status = [{"key": k, "ok": v, "text": ""} for k, v in status_ok.items()]
    return {s["key"]: s["state"] for s in common.step_states(status, counts)}


ALL_SET = {"ai_key": True, "master_cv": True, "role_profile": True, "search": True}


def test_stepper_fresh_install_starts_at_setup():
    states = _states({k: False for k in ALL_SET}, {})
    assert states == {"setup": "current", "searches": "todo", "scrape": "todo",
                      "review": "todo", "approved": "todo"}


def test_stepper_follows_the_facts():
    assert _states(ALL_SET, {})["scrape"] == "current"
    assert _states(ALL_SET, {"new": 3}) == {
        "setup": "done", "searches": "done", "scrape": "done", "review": "current", "approved": "todo"}
    assert _states(ALL_SET, {"new": 1, "scored": 2})["review"] == "done"
    done = _states(ALL_SET, {"scored": 1, "approved": 1})
    assert set(done.values()) == {"done"}
    assert _states(ALL_SET, {"applied": 1})["approved"] == "done"


def test_stepper_setup_needs_key_cv_and_profile():
    assert _states({**ALL_SET, "master_cv": False}, {"new": 1})["setup"] == "current"
    assert _states({**ALL_SET, "search": False}, {})["searches"] == "current"


def test_logo_files_exist_with_the_right_sizes():
    from PIL import Image

    assert Image.open(common.LOGO_PATH).size == (256, 256)
    assert Image.open(paths.REPO_ROOT / "docs" / "logo.png").size == (512, 512)
    ico = Image.open(paths.REPO_ROOT / "packaging" / "jobpilot.ico")
    assert sorted(ico.info["sizes"]) == [(n, n) for n in (16, 32, 48, 64, 128, 256)]
    assert common.logo_data_uri().startswith("data:image/png;base64,")


def test_open_folder_uses_startfile_for_a_file_or_folder(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(common.os, "startfile", opened.append, raising=False)
    cv = tmp_path / "cv.docx"
    cv.write_bytes(b"x")
    assert common.open_folder(cv) and common.open_folder(tmp_path)
    assert opened == [str(tmp_path), str(tmp_path)]
    assert not common.open_folder(tmp_path / "missing" / "cv.docx")      # folder does not exist


def test_open_folder_is_a_no_op_without_startfile(tmp_path, monkeypatch):
    monkeypatch.delattr(common.os, "startfile", raising=False)
    assert not common.can_open_folders()
    assert common.open_folder(tmp_path) is False                          # no crash on other systems


def test_addon_url_paths_are_unique_and_never_collide_with_core_pages():
    from jobpilot.ui.app import addon_url_paths

    core = {"setup", "stats", "addon-cover-letters"}
    paths_ = addon_url_paths(["Cover Letters", "Cover Letters", "✉️ Notes", "!!!", "Cover letters"], core)
    assert paths_ == ["addon-cover-letters-2", "addon-cover-letters-3", "addon-notes", "addon-page",
                      "addon-cover-letters-4"]
    assert len(set(paths_)) == len(paths_) and not set(paths_) & core
