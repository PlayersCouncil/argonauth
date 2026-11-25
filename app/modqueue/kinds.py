"""The kinds of item the queue holds. Whichever app owns a kind registers it
from its AppConfig.ready(), so the queue knows nothing about usernames.

A kind has a label and, optionally, decisions: buttons shown on an open item
beside the queue's own (Mark Addressed, Add Note). A decision's function is
called as fn(item, by, note); it does the work and returns the sentence shown
to the admin. Raising ValidationError leaves the item open and shows the
reason instead. An item whose decision succeeds is marked addressed.
"""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Decision:
    key: str
    label: str
    run: callable
    # How the item's log puts it, a whole sentence: "{who} approved this"
    done: str = ""
    # Asked in the site's confirmation dialog before it is sent; "" for no question
    confirm: str = ""
    danger: bool = False


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    decisions: tuple = field(default_factory=tuple)
    # Template drawn inside an item's row to show its data
    template: str = ""
    # True for a kind whose asker was promised an answer: the queue's own "Mark Addressed"
    # (which tells nobody anything) is then not offered, and an open item is closed only
    # by one of the decisions.
    must_decide: bool = False
    # fn(item) -> the item's title in the reader's language. Without one, the title
    # stored when the item was made (English) is shown.
    title: callable = None

    def title_of(self, item):
        return self.title(item) if self.title else item.title

    def decision(self, key):
        return next((d for d in self.decisions if d.key == key), None)


KINDS = {}


def register(kind):
    KINDS[kind.key] = kind


def get(key):
    return KINDS.get(key) or Kind(key=key, label=key)
