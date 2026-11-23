"""No flash of bare, unstyled text in Firefox (Ketura, 2026-11-23).

Firefox does not always wait for a page's stylesheets before it first paints:
when they are a moment late it draws the bare text, then redraws it styled.
Clicking quickly between Sign In and Register showed it. The page's <body> is
now `hidden` until the last stylesheet arrives (layouts/base.html, argonauth.css).

This runs in Firefox whatever browser the rest of the run uses, and is skipped
if Playwright's Firefox is not installed (`python -m playwright install firefox`).
It makes every stylesheet arrive late, moves between the two pages as fast as a
person could click, and asks the browser when it first painted anything.
"""
import random
import time

import pytest
from playwright.sync_api import Error

# Runs in every page before anything else. It only watches: asking the browser for
# an element's style here would itself force an early layout and spoil the measurement.
PROBE = """
(() => {
  const rec = {page: location.pathname, painted: null, styled: null};
  new PerformanceObserver(list => {
    for (const entry of list.getEntries()) if (entry.name === 'first-contentful-paint') rec.painted = entry.startTime;
  }).observe({type: 'paint', buffered: true});
  const watch = () => {
    const links = [...document.querySelectorAll('head > link[rel=stylesheet]')];
    if (document.body && links.length >= 3 && links.every(link => link.sheet)) { rec.styled = performance.now(); return; }
    setTimeout(watch, 1);
  };
  watch();
  addEventListener('pagehide', () => {
    const all = JSON.parse(sessionStorage.getItem('flash') || '[]');
    all.push(rec);
    sessionStorage.setItem('flash', JSON.stringify(all));
  });
})();
"""
# The watcher looks every few milliseconds, so a paint this close before "styled" is the same moment
SAME_MOMENT_MS = 15


@pytest.fixture
def firefox(playwright):
    try:
        browser = playwright.firefox.launch()
    except Error as e:
        pytest.skip(f"Playwright's Firefox is not installed (python -m playwright install firefox): {str(e)[:80]}")
    yield browser
    browser.close()


def late(route):
    time.sleep(0.15)
    route.continue_()


def test_nothing_is_painted_before_the_stylesheets_arrive(firefox, base_url):
    page = firefox.new_page(viewport={"width": 1280, "height": 900})
    page.add_init_script(PROBE)
    page.route("**/*.css", late)
    page.goto(base_url + "/accounts/login/")
    random.seed(7)
    for _ in range(24):
        target = "Register" if "/login/" in page.url else "Sign In"
        page.locator("nav.tabs a", has_text=target).click(no_wait_after=True)
        time.sleep(random.choice([0, 0.02, 0.05, 0.1, 0.3]))  # sometimes before the page has finished arriving
        page.wait_for_url(lambda url: True)
    page.wait_for_load_state("load")
    page.goto(base_url + "/privacy/")
    loads = page.evaluate("JSON.parse(sessionStorage.getItem('flash') || '[]')")
    assert len(loads) >= 20

    judged = [load for load in loads if load["painted"] is not None]
    assert len(judged) >= 10, "too few page loads got as far as painting to judge"
    flashed = [load for load in judged if load["styled"] is None or load["painted"] < load["styled"] - SAME_MOMENT_MS]
    assert not flashed, f"{len(flashed)} of {len(judged)} page loads painted before their stylesheets were in: {flashed[:3]}"
