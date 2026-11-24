"""The UX audit's admin findings (M-14, M-15, U-45, U-50): what can be checked
without a browser."""
import re
from pathlib import Path

import pytest
from allauth.mfa.totp.internal.auth import TOTP

from .helpers import make_user
from .test_hardening import staff_browser

pytestmark = pytest.mark.django_db
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def section_names(html):
    return [re.sub(r"<[^>]+>", "", name).strip() for name in re.findall(r"<caption>(.*?)</caption>", html, re.S)]


# --- U-50 ------------------------------------------------------------------------------------

def test_the_dashboard_has_one_accounts_section_and_plain_names_for_the_others():
    html = staff_browser().get("/admin/").content.decode()
    names = section_names(html)
    assert names.count("Accounts") == 1, names
    assert "Email addresses" in names and "Connected logins" in names, names
    assert "Social Accounts" not in names


def test_groups_are_not_offered_on_the_dashboard():
    browser = staff_browser()
    assert "/admin/auth/group/" not in browser.get("/admin/").content.decode()
    assert browser.get("/admin/auth/group/").status_code == 404


# --- M-15 ------------------------------------------------------------------------------------

def test_the_user_page_puts_active_before_the_password_and_folds_the_pickers_away():
    frodo = make_user()
    html = staff_browser().get(f"/admin/accounts/user/{frodo.pk}/change/").content.decode()
    assert html.index('id="id_is_active"') < html.index("Reset password")
    pickers = html.index('id="id_groups"')
    assert html.rfind("<details", 0, pickers) > html.index('id="id_is_superuser"')  # in a folded section


def test_fields_are_16px_on_a_phone_so_ios_does_not_zoom():
    css = (STATIC / "argonauth-admin.css").read_text()
    block = css[css.index("@media (max-width: 46rem), (pointer: coarse)"):]
    assert "#toolbar form #searchbar" in block and "font-size: 1rem" in block


# --- M-14 ------------------------------------------------------------------------------------

def test_remove_two_factor_has_a_real_cancel_button_and_a_reason_box_that_fits():
    frodo = make_user()
    TOTP.activate(frodo, SECRET)
    html = staff_browser().get(f"/admin/accounts/user/{frodo.pk}/remove-two-factor/").content.decode()
    cancel = re.search(r'<a href="([^"]+)" class="([^"]+)">Cancel</a>', html)
    assert cancel and cancel.group(1) == f"/admin/accounts/user/{frodo.pk}/change/"
    assert "button" in cancel.group(2).split() and "closelink" not in cancel.group(2)
    assert '<form method="post" class="remove-two-factor">' in html
    css = (STATIC / "argonauth-admin.css").read_text()
    assert re.search(r"\.remove-two-factor textarea \{[^}]*width: 100%[^}]*font-size: 1rem", css)
    assert "a.button.cancel-button:link" in css


# --- U-45 ------------------------------------------------------------------------------------

def test_a_long_display_name_is_cut_short_in_the_header():
    css = (STATIC / "bars.css").read_text()
    tail = css[css.index("U-45"):]
    assert re.search(r"\.top-user \{[^}]*max-width: 16em[^}]*text-overflow: ellipsis", tail)
