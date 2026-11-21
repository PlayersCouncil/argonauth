from django import template

register = template.Library()


@register.filter
def without_placeholder(field):
    """allauth repeats each label as placeholder text. Every field here has a
    visible label, so the placeholder is noise (and vanishes as you type)."""
    field.field.widget.attrs.pop("placeholder", None)
    return field
