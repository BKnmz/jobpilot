"""Browser end-to-end test: choose an OpenAI-compatible AI in Settings, save, test it (fake local server)."""
import pytest
from playwright.sync_api import expect

from e2e_helpers import expand, open_app, open_settings, press, reload, select_option, wait_text
from fake_openai_server import FakeOpenAIServer

pytestmark = pytest.mark.e2e


def choose_compatible(page) -> None:
    open_settings(page)
    select_option(page, "AI service", "OpenAI-compatible")


def test_switch_to_openai_compatible_save_and_test(app_factory, page):
    with FakeOpenAIServer() as server:
        app = app_factory(demo_llm=False)
        main = page.locator('[data-testid="stMain"]')
        open_app(page, app.url)
        choose_compatible(page)
        assert app.query("SELECT value FROM settings WHERE key='llm_provider'")[0]["value"] == "openai_compat"
        select_option(page, "Service", "Custom")
        main.get_by_label("Server address", exact=True).fill(server.url)
        main.get_by_label("AI key (optional)", exact=True).fill(server.key)
        press(page, "save_compat")
        env = (app.home / ".env").read_text(encoding="utf-8")
        assert f"OPENAI_COMPAT_BASE_URL={server.url}" in env and "OPENAI_COMPAT_PRESET=custom" in env
        assert f"OPENAI_COMPAT_API_KEY={server.key}" in env
        wait_text(page, "is set up")

        main.get_by_role("button", name="Test my AI key").click()
        wait_text(page, "Scoring model")
        expect(main).to_contain_text("Writing model gpt-9 works")
        expect(main).to_contain_text("Scoring model gpt-9-mini works")
        assert server.key not in page.inner_text("body")

        expand(page, "Choose models")
        main.get_by_role("button", name="Load the models my key can use").click()
        expect(main.get_by_label("Model for scoring jobs", exact=True)).to_have_value("gpt-9-mini")

        reload(page)                                     # the choice survives a reload
        expect(main.get_by_label("Server address", exact=True)).to_have_value(server.url)


def test_local_preset_hides_the_key_field(app_factory, page):
    app = app_factory(demo_llm=False)
    open_app(page, app.url)
    choose_compatible(page)
    main = page.locator('[data-testid="stMain"]')
    expect(main.get_by_label("AI key", exact=True)).to_have_count(1)                      # OpenAI needs one
    select_option(page, "Service", "Ollama")
    expect(main.get_by_label("Server address", exact=True)).to_have_value("http://localhost:11434/v1")
    expect(main.get_by_label("AI key", exact=True)).to_have_count(0)
