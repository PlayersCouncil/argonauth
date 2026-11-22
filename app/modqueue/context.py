from . import queue


def mod_queue(request):
    """How many items are waiting, for the header link admins see."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or not user.is_staff:
        return {}
    return {"mod_queue_open": queue.open_count()}
