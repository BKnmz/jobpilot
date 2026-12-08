"""Browser end-to-end test: choose an OpenAI-compatible AI in Setup, save, test it (fake local server)."""
import pytest
from playwright.sync_api import expect

from e2e_helpers import click, open_app, settle, tab, text_of, wait_text
from fake_openai_server import FakeOpenAIServer

pytestmark = pytest.mark.e2e


def select_option(page, label: str, option: str) -> None:
    page.locator('[data-testid="stMain"]').get_by_role("combobox", name=label).click()
    choice = page.get_by_role("option", name=option).first
    try:
        choice.wait_for(timeout=1500)
    except Exception:                         # the first click only focused the box
        page.keyboard.press("ArrowDown")
    choice.click()
    settle(page)


def test_switch_to_openai_compatible_save_and_test(app_factory, page):
    with FakeOpenAIServer() as server:
        app = app_factory(demo_llm=False)
        main = page.locator('[data-testid="stMain"]')
        open_app(page, app.url)
        tab(page, "1 Setup")
        assert "Choose your AI" in text_of(page)

        select_option(page, "Provider", "OpenAI-compatible")
        assert app.query("SELECT value FROM settings WHERE key='llm_provider'")[0]["value"] == "openai_compat"
        select_option(page, "Service", "Custom")
        main.get_by_label("Server address (base URL)", exact=True).fill(server.url)
        main.get_by_label("API key (optional)").fill(server.key)
        click(page, "Save AI settings")
        env = (app.home / ".env").read_text(encoding="utf-8")
        assert f"OPENAI_COMPAT_BASE_URL={server.url}" in env and "OPENAI_COMPAT_PRESET=custom" in env
        assert f"OPENAI_COMPAT_API_KEY={server.key}" in env
        wait_text(page, "is set up")

        click(page, "Test my AI key")
        wait_text(page, "Writing model")
        body = " ".join(text_of(page).split())
        assert "Writing model gpt-9 works" in body and "Scoring model gpt-9-mini works" in body
        assert server.key not in body

        # models can be loaded and chosen under Advanced
        page.locator("summary").filter(has_text="Advanced: choose models").click()
        click(page, "Load the models my key can use")
        expect(main.get_by_label("Model for scoring jobs")).to_have_value("gpt-9-mini")

        # the choice survives a reload
        open_app(page, app.url)
        tab(page, "1 Setup")
        expect(main.get_by_label("Server address (base URL)", exact=True)).to_have_value(server.url)


def test_local_preset_hides_the_key_field(app_factory, page):
    app = app_factory(demo_llm=False)
    open_app(page, app.url)
    tab(page, "1 Setup")
    select_option(page, "Provider", "OpenAI-compatible")
    main = page.locator('[data-testid="stMain"]')
    assert main.get_by_label("API key").count() == 1                      # OpenAI needs one
    select_option(page, "Service", "Ollama")
    expect(main.get_by_label("Server address (base URL)", exact=True)).to_have_value("http://localhost:11434/v1")
    assert main.get_by_label("API key").count() == 0
