from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from . import kinds, queue
from .models import Item

PER_PAGE = 30


def staff_only(view):
    """Signed-out visitors go to sign in; members get the "Not allowed" page.
    (Two-factor for staff is enforced by StaffTwoFactorMiddleware.)"""

    @wraps(view)
    @login_required
    def wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapped


def _action_labels():
    # Whole sentences, the person in {who}: a translation can put them where its
    # language wants them (U-40)
    labels = {
        queue.REQUESTED: _("{who} asked"),
        queue.ADDRESSED: _("{who} marked this addressed"),
        queue.REOPENED: _("{who} reopened this"),
        queue.NOTE: _("{who} added a note"),
        queue.WITHDRAWN: _("{who} withdrew the request"),
        queue.SUPERSEDED: queue.superseded_sentence(),
    }
    for kind in kinds.KINDS.values():
        for decision in kind.decisions:
            labels.setdefault(decision.key, decision.done or decision.label)
    return labels


@staff_only
def mod_queue(request):
    status = request.GET.get("status", Item.OPEN)
    if status not in (Item.OPEN, Item.ADDRESSED, "all"):
        status = Item.OPEN
    q = request.GET.get("q", "").strip()
    one = request.GET.get("item", "")

    items = Item.objects.select_related("subject").prefetch_related("events__user")
    if one.isdigit():
        # One item, from the link in an email: whatever its status
        items = items.filter(pk=int(one))
        status = "all"
    else:
        if status != "all":
            items = items.filter(status=status)
        if q:
            items = items.filter(
                Q(title__icontains=q) | Q(events__note__icontains=q) | Q(subject__username__icontains=q)
            ).distinct()

    page = Paginator(items, PER_PAGE).get_page(request.GET.get("page"))
    labels = _action_labels()
    for item in page:
        item.kind_info = kinds.get(item.kind)
        item.shown_title = item.kind_info.title_of(item)
        item.log = list(item.events.all())
        for event in item.log:
            who = format_html('<strong translate="no">{}</strong>', event.user.username) if event.user else format_html("<strong>{}</strong>", _("System"))
            event.sentence = format_html(str(labels.get(event.action, "{who}: " + event.action)), who=who)
    return render(
        request,
        "modqueue/queue.html",
        {
            "page": page,
            "status": status,
            "q": q,
            "one": one if one.isdigit() else "",
            "statuses": [(Item.OPEN, _("Open")), (Item.ADDRESSED, _("Addressed")), ("all", _("All"))],
        },
    )


@staff_only
@require_POST
def mod_queue_act(request, pk):
    item = get_object_or_404(Item, pk=pk)
    action = request.POST.get("action", "")
    note = request.POST.get("note", "").strip()[:2000]

    if action == "address" and kinds.get(item.kind).must_decide and item.is_open:
        messages.error(request, _("This one needs a decision: the person was promised an answer."))
    elif action == "address":
        queue.address(item, request.user, note)
        messages.success(request, _("Marked addressed. It stays in the list under Addressed."))
    elif action == "reopen":
        queue.reopen(item, request.user, note)
        messages.success(request, _("Reopened."))
    elif action == "note":
        if note:
            queue.add_note(item, request.user, note)
            messages.success(request, _("Note added."))
        else:
            messages.error(request, _("Write the note first."))
    else:
        try:
            said = queue.decide(item, request.user, action, note)
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))
        else:
            if said:
                messages.success(request, said)
            else:
                messages.error(request, _("That can't be done to this item any more."))

    back = request.POST.get("back", "")
    # Back to the same filter and page: only ever a query string on the queue's own address
    return redirect(reverse("mod_queue") + (back if back.startswith("?") else ""))
