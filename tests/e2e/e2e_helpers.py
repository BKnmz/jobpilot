"""Small helpers for driving Streamlit pages."""
import time

from playwright.sync_api import Locator, Page, expect


def assert_no_exception(page: Page) -> None:
    boxes = page.locator('[data-testid="stException"]')
    if boxes.count():
        raise AssertionError("Streamlit exception box on the page:\n" + boxes.first.inner_text()[:1500])


def settle(page: Page, timeout: float = 60000) -> None:
    """Wait until Streamlit has finished running (also across st.rerun()) and show no exception."""
    end = time.time() + timeout / 1000
    quiet = 0
    while time.time() < end:
        running = page.locator('[data-testid="stStatusWidget"]').count() > 0
        quiet = 0 if running else quiet + 1
        if quiet >= 4:
            break
        time.sleep(0.15)
    else:
        raise AssertionError("Streamlit kept running past the timeout")
    assert_no_exception(page)


def _wait_for_page(page: Page) -> None:
    page.locator(".jp-footer").wait_for(timeout=60000)      # the footer is drawn after the page
    settle(page)


def open_app(page: Page, url: str) -> None:
    page.goto(url)
    _wait_for_page(page)


def reload(page: Page) -> None:
    """A browser reload: a new Streamlit session on the same address."""
    page.reload()
    _wait_for_page(page)


def keyed(page: Page, key: str) -> Locator:
    """The element of the widget or container with this Streamlit key."""
    return page.locator(f".st-key-{key}")


def click(page: Page, target: Locator) -> None:
    """Click and wait for the rerun to finish."""
    target.click()
    try:   # give the rerun a moment to start, otherwise settle() can return before it began
        page.locator('[data-testid="stStatusWidget"]').first.wait_for(state="attached", timeout=1500)
    except Exception:
        pass
    settle(page)


def press(page: Page, key: str) -> None:
    """Click the button with this Streamlit key."""
    click(page, keyed(page, key).get_by_role("button"))


def button(page: Page, name: str) -> Locator:
    return page.get_by_role("button", name=name, exact=True)


def enter(page: Page, field: Locator, text: str) -> None:
    """Type into a field and leave it, as a user does (Streamlit commits a text field on blur)."""
    field.fill(text)
    field.press("Tab")
    settle(page)


def expand(page: Page, label: str) -> None:
    page.locator("summary").filter(has_text=label).first.click()
    settle(page)


def select_option(page: Page, label: str, option: str) -> None:
    """Pick an option in a selectbox by its label."""
    page.locator('[data-testid="stMain"]').get_by_role("combobox", name=label, exact=True).click()
    choice = page.get_by_role("option", name=option).first
    try:
        choice.wait_for(timeout=1500)
    except Exception:                         # the first click only focused the box
        page.keyboard.press("ArrowDown")
    click(page, choice)


def upload(page: Page, scope: Locator, path) -> None:
    scope.locator('input[type="file"]').set_input_files(str(path))
    settle(page)


def open_settings(page: Page) -> None:
    page.get_by_role("link", name="Settings").first.click()
    expect(keyed(page, "back_home")).to_be_visible()
    settle(page)


def back_home(page: Page) -> None:
    press(page, "back_home")
    expect(keyed(page, "find_jobs")).to_be_visible()


def wait_text(page: Page, text: str, timeout: float = 60000) -> None:
    expect(page.get_by_text(text).first).to_be_visible(timeout=timeout)
    assert_no_exception(page)
