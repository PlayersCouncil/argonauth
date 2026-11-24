from django import template

register = template.Library()


@register.filter
def without_placeholder(field):
    """allauth repeats each label as placeholder text. Every field here has a
    visible label, so the placeholder is noise (and vanishes as you type)."""
    field.field.widget.attrs.pop("placeholder", None)
    return field


@register.simple_tag(takes_context=True)
def code_button_wait(context):
    """Seconds the button that submits an emailed code must still wait (accounts/codes.py).
    Used as data-countdown on that button; nothing is rendered for 0."""
    from accounts import codes

    request = context.get("request")
    return codes.button_wait(request) if request is not None and hasattr(request, "session") else 0
