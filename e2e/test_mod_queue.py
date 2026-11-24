"""Asking for a username change, and the moderation queue an admin answers it in."""
import re
import time

from playwright.sync_api import Page, expect

from .conftest import PASSWORD, admin_sign_in, confirm_dialog, sign_in, sign_out, sign_up, submit
from .test_every_page import PHONE, check


def ask(page: Page, base_url, wanted, reason="Browser test: it's what they call me in Bree."):
    page.goto(base_url + "/")
    page.get_by_role("link", name="Request Username Change").click()
    expect(page.locator("h1")).to_have_text("Request Username Change")
    page.fill("#id_username", wanted)
    page.fill("#id_reason", reason)
    submit(page)


def queue_item(page: Page, text):
    return page.locator(".queue-item", has_text=text)


def test_asking_for_a_username_change_and_withdrawing_it(page: Page, base_url, member):
    wanted = member.username + "_new"
    ask(page, base_url, wanted)
    expect(page.locator(".messages")).to_contain_text("Request sent.")
    expect(page.locator("#id_username")).to_have_value(member.username)  # nothing has changed yet
    expect(page.locator(".notice")).to_contain_text(wanted)

    page.get_by_role("link", name="See Request").click()
    expect(page.locator("main")).to_contain_text("An admin hasn't decided yet")
    expect(page.locator("#id_reason")).to_have_count(0)  # one request at a time
    check(page)
    page.get_by_role("button", name="Withdraw Request").click()
    confirm_dialog(page)
    expect(page.locator(".messages")).to_contain_text("Request withdrawn.")
    expect(page.locator(".notice")).to_have_count(0)


def test_a_request_for_a_name_that_cannot_be_had_is_refused_at_the_form(page: Page, base_url, member):
    for wanted, why in (("frodo", "taken"), ("Moderator", "reserved"), (member.username, "your username already")):
        ask(page, base_url, wanted)
        expect(page.locator(".field.has-error")).to_contain_text(why)
    ask(page, base_url, member.username + "_x", reason="")
    expect(page.locator(".field.has-error")).to_contain_text("required")
    page.goto(base_url + "/")
    expect(page.locator(".notice")).to_have_count(0)


def test_a_member_cannot_open_the_mod_queue(page: Page, base_url, member):
    assert page.goto(base_url + "/moderation/").status == 403
    expect(page.locator(".who")).not_to_contain_text("Mod Queue")


def test_an_admin_is_emailed_approves_and_the_username_changes(page: Page, base_url, member, mail):
    wanted = member.username + "_ok"
    ask(page, base_url, wanted)
    sign_out(page, base_url)

    # Every admin is emailed, with a link straight to the item
    subject, text = mail.latest("admin@example.com", subject=f"Mod queue: {member.username} asks to become {wanted}")
    assert "Browser test: it's what they call me in Bree." in text
    link = re.search(r"http://\S+/moderation/\?item=\d+", text).group(0)

    admin_sign_in(page, base_url)
    page.goto(base_url + "/")
    expect(page.locator(".who .queue-link .count")).to_be_visible()
    page.goto(link)
    expect(page.locator(".queue-item")).to_have_count(1)
    page.get_by_role("link", name="Showing one item. See the whole queue.").click()

    item = queue_item(page, f"{member.username} asks to become {wanted}")
    expect(item).to_contain_text("Browser test: it's what they call me in Bree.")
    check(page)
    item.locator("textarea").fill("Browser test: fine by me.")
    item.get_by_role("button", name="Approve").click()
    confirm_dialog(page, accept=False)  # asked first, in our own dialog; "Cancel" changes nothing
    expect(item.get_by_role("button", name="Approve")).to_be_visible()
    item.get_by_role("button", name="Approve").click()
    confirm_dialog(page)
    expect(page.locator(".messages")).to_contain_text(f"{member.username} is now {wanted}")

    # Gone from the open list, still there under Addressed with who did what
    expect(queue_item(page, wanted)).to_have_count(0)
    page.select_option("#queue-status", "addressed")
    item = queue_item(page, f"{member.username} asks to become {wanted}")
    expect(item.locator(".queue-log")).to_contain_text(re.compile(r"admin\s+approved this"))
    expect(item.locator(".queue-log")).to_contain_text("Browser test: fine by me.")
    expect(item.get_by_role("button", name="Reopen")).to_be_visible()
    expect(item.get_by_role("button", name="Approve")).to_have_count(0)
    page.set_viewport_size(PHONE)
    check(page)
    sign_out(page, base_url)

    # The person is told, and signs in under the new name
    _, text = mail.latest(member.email, subject=f"Your new username is {wanted}")
    assert f"now {wanted}" in text and "Browser test: fine by me." in text
    sign_in(page, base_url, wanted, PASSWORD)
    expect(page.locator("#id_username")).to_have_value(wanted)


def test_an_admin_declines_with_a_note_and_can_reopen(page: Page, base_url, member, mail):
    wanted = member.username + "_no"
    ask(page, base_url, wanted)
    sign_out(page, base_url)

    admin_sign_in(page, base_url)
    page.goto(base_url + "/moderation/")
    title = f"{member.username} asks to become {wanted}"
    item = queue_item(page, title)
    item.get_by_role("button", name="Add Note").click()
    expect(page.locator(".messages")).to_contain_text("Write the note first.")
    item = queue_item(page, title)
    item.locator("textarea").fill("Browser test: too close to another player's name.")
    item.get_by_role("button", name="Decline").click()
    confirm_dialog(page)  # asked first: declining emails the person
    expect(page.locator(".messages")).to_contain_text("Declined.")

    page.goto(base_url + "/moderation/?status=all&q=" + member.username)
    item = queue_item(page, title)
    expect(item.locator(".badge")).to_have_text("Addressed")
    item.get_by_role("button", name="Reopen").click()
    expect(queue_item(page, title).locator(".badge")).to_have_text("Open")
    # A username request has no "Mark Addressed": the person was promised an answer
    expect(queue_item(page, title).get_by_role("button", name="Mark Addressed")).to_have_count(0)
    queue_item(page, title).locator("textarea").fill("Browser test: too close to another player's name.")
    queue_item(page, title).get_by_role("button", name="Decline").click()
    confirm_dialog(page)
    expect(page.locator(".messages")).to_contain_text("Declined.")
    sign_out(page, base_url)

    _, text = mail.latest(member.email, subject="Your username request was declined")
    assert "declined" in text and "too close to another player's name" in text
    sign_in(page, base_url, member.username, PASSWORD)
    expect(page.locator("#id_username")).to_have_value(member.username)
    expect(page.locator(".notice")).to_have_count(0)


def test_without_javascript_the_site_is_not_offered(browser, base_url):
    """Not a lesser version of the pages: a notice, and nothing to use."""
    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    try:
        for path in ("/accounts/login/", "/accounts/signup/", "/"):
            page.goto(base_url + path)
            expect(page.locator(".nojs h1")).to_have_text("JavaScript is switched off")
            expect(page.locator(".mid")).to_be_hidden()
            expect(page.locator("form").first).to_be_hidden()
            expect(page.locator(".brand")).to_be_visible()
        # The one page that can be read all the same (audit U-43)
        page.goto(base_url + "/privacy/")
        expect(page.locator("main h1")).to_have_text("Privacy")
        expect(page.locator(".nojs h1")).to_have_count(0)
    finally:
        context.close()


# --- Second round of cases (the test-case sheet: USR-03, USR-04, MOD-05, MOD-06) -----

def test_only_one_request_can_be_pending(page: Page, base_url, member):
    """USR-03 (Ketura, 2026-11-22: refused, only one at a time)"""
    first = member.username + "_one"
    ask(page, base_url, first)
    expect(page.locator(".messages")).to_contain_text("Request sent.")
    # The button now leads to the request that is waiting, not to a second form
    page.get_by_role("link", name="Request Username Change").click()
    expect(page.locator("main")).to_contain_text(first)
    expect(page.locator("#id_username, #id_reason")).to_have_count(0)
    # A second request sent anyway (a stale tab, a script) is not taken
    token = page.locator("input[name=csrfmiddlewaretoken]").first.input_value()
    page.request.post(
        base_url + "/username/",
        form={"csrfmiddlewaretoken": token, "username": member.username + "_two", "reason": "again"},
        headers={"Referer": base_url + "/username/"},
    )
    page.goto(base_url + "/username/")
    expect(page.locator("main")).to_contain_text(first)
    expect(page.locator("main")).not_to_contain_text(member.username + "_two")


def test_the_old_username_stops_working_and_is_kept_from_others(page: Page, base_url, member, admin_page, person, elsewhere):
    """USR-04 (Ketura, 2026-11-22: held for a month). That it is free again after the month
    cannot be waited for here; tests/test_hardening.py covers the lapse."""
    old, new = member.username, member.username + "_new"
    ask(page, base_url, new)
    admin_page.goto(f"{base_url}/moderation/?q={old}")
    item = queue_item(admin_page, f"{old} asks to become {new}")
    item.get_by_role("button", name="Approve").click()
    confirm_dialog(admin_page)
    expect(admin_page.locator(".messages")).to_contain_text(f"{old} is now {new}")

    sign_out(page, base_url)
    sign_in(page, base_url, old, member.password)
    expect(page.locator(".field.has-error, .errorlist").first).to_be_visible()
    sign_in(page, base_url, new, member.password)
    expect(page.locator("#id_username")).to_have_value(new)

    # Nobody else can register the old name, in any capitals...
    other = type(person)()
    for attempt in (old, old.upper()):
        elsewhere.goto(base_url + "/accounts/signup/")
        for field, value in (("username", attempt), ("email", other.email), ("display_name", other.display_name),
                             ("password1", other.password), ("password2", other.password)):
            elsewhere.fill(f"#id_{field}", value)
        time.sleep(2.2)
        submit(elsewhere)
        expect(elsewhere.locator(".field.has-error:has(#id_username)")).to_contain_text("in use recently")
    # ...nor ask for it; only the person who had it may go back to it
    ask(page, base_url, old, reason="Browser test: changed my mind")
    expect(page.locator(".messages")).to_contain_text("Request sent.")


def test_approving_a_name_taken_since_is_refused(page: Page, base_url, member, admin_page, person, mail, elsewhere):
    """MOD-05"""
    other = type(person)()
    wanted = other.username
    ask(page, base_url, wanted)
    expect(page.locator(".messages")).to_contain_text("Request sent.")
    sign_up(elsewhere, base_url, other, mail)  # someone registers that very name while the request waits

    admin_page.goto(f"{base_url}/moderation/?q={member.username}")
    title = f"{member.username} asks to become {wanted}"
    queue_item(admin_page, title).get_by_role("button", name="Approve").click()
    confirm_dialog(admin_page)
    expect(admin_page.locator(".messages .error")).to_have_text("That username is taken.")
    item = queue_item(admin_page, title)
    expect(item.locator(".badge")).to_have_text("Open")  # still there to be declined
    expect(item.locator(".queue-log li")).to_have_count(1)

    page.goto(base_url + "/")
    expect(page.locator("#id_username")).to_have_value(member.username)
    item.locator("textarea").fill("Browser test: someone registered it first.")
    item.get_by_role("button", name="Decline").click()
    confirm_dialog(admin_page)
    expect(admin_page.locator(".messages")).to_contain_text("Declined.")


def test_the_second_admin_to_act_is_told_it_was_already_dealt_with(page: Page, base_url, member, admin_page, browser, admin_state):
    """MOD-06. Locally there is one admin, so the second is the same admin in another browser."""
    wanted = member.username + "_two"
    ask(page, base_url, wanted)
    title = f"{member.username} asks to become {wanted}"
    second_context = browser.new_context(storage_state=admin_state)
    second = second_context.new_page()
    try:
        for admin in (admin_page, second):
            admin.goto(f"{base_url}/moderation/?q={member.username}")
            expect(queue_item(admin, title).get_by_role("button", name="Approve")).to_be_visible()

        queue_item(admin_page, title).get_by_role("button", name="Decline").click()
        confirm_dialog(admin_page)
        expect(admin_page.locator(".messages")).to_contain_text("Declined.")

        # The second admin's page is stale: it still offers Approve
        queue_item(second, title).get_by_role("button", name="Approve").click()
        confirm_dialog(second)
        expect(second.locator(".messages")).to_contain_text("can't be done to this item any more")
        second.goto(f"{base_url}/moderation/?status=all&q={member.username}")
        item = queue_item(second, title)
        expect(item.locator(".badge")).to_have_text("Addressed")
        expect(item.locator(".queue-log")).to_contain_text("declined this")
        expect(item.locator(".queue-log")).not_to_contain_text("approved this")
    finally:
        second_context.close()
    page.goto(base_url + "/")
    expect(page.locator("#id_username")).to_have_value(member.username)
