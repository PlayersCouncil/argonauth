"""Asking for a username change, and the moderation queue an admin answers it in."""
import re

from playwright.sync_api import Page, expect

from .conftest import PASSWORD, confirm_dialog, sign_in, sign_out, submit
from .test_admin import admin_sign_in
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
    _, text = mail.latest(member.email, subject="Your username request")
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
    expect(page.locator(".messages")).to_contain_text("Declined.")

    page.goto(base_url + "/moderation/?status=all&q=" + member.username)
    item = queue_item(page, title)
    expect(item.locator(".badge")).to_have_text("Addressed")
    item.get_by_role("button", name="Reopen").click()
    expect(queue_item(page, title).locator(".badge")).to_have_text("Open")
    queue_item(page, title).get_by_role("button", name="Mark Addressed").click()
    expect(page.locator(".messages")).to_contain_text("Marked addressed.")
    sign_out(page, base_url)

    _, text = mail.latest(member.email, subject="Your username request")
    assert "declined" in text and "too close to another player's name" in text
    sign_in(page, base_url, member.username, PASSWORD)
    expect(page.locator("#id_username")).to_have_value(member.username)
    expect(page.locator(".notice")).to_have_count(0)


def test_without_javascript_the_site_is_not_offered(browser, base_url):
    """Not a lesser version of the pages: a notice, and nothing to use."""
    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    try:
        for path in ("/accounts/login/", "/accounts/signup/", "/privacy/", "/"):
            page.goto(base_url + path)
            expect(page.locator(".nojs h1")).to_have_text("JavaScript is switched off")
            expect(page.locator(".mid")).to_be_hidden()
            expect(page.locator("form").first).to_be_hidden()
            expect(page.locator(".brand")).to_be_visible()
    finally:
        context.close()
