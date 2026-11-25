"""The rules for making and showing links. Every caller goes through here:
the Link API, the admin, and (later) the TLHH / CobraCards claim forms."""
from dataclasses import dataclass

from django.db import IntegrityError, transaction

from .models import ClientProfile, Link, LinkEvent
from .systems import ADMIN, PROOFS, SYSTEMS, VISIBLE_PRIMARY

CREATED, EXISTS, CONFLICT, PROOF_REFUSED, OVER_LIMIT = (
    "created", "exists", "conflict", "proof_refused", "over_limit",
)


@dataclass(frozen=True)
class Result:
    outcome: str
    link: Link | None = None


def record(action, outcome, *, actor="", user=None, system="", external_id="", external_name="", proof="", ip=""):
    LinkEvent.objects.create(
        action=action, outcome=outcome, actor=actor[:120], user=user, system=system,
        external_id=external_id[:64], external_name=external_name[:100], proof=proof[:100], ip=ip[:45],
    )


def create_link(*, user, system, external_id, external_name, proof, linked_by, by_admin=False):
    """Link an old account to `user`, or say why not. Does not write the audit log."""
    rules = SYSTEMS[system]
    allowed = proof in PROOFS and (by_admin or (proof != ADMIN and proof in rules.proofs))
    if not allowed:
        return Result(PROOF_REFUSED)

    with transaction.atomic():
        # Lock the account row so two requests for one person cannot both pass the limit
        type(user).objects.select_for_update().get(pk=user.pk)
        mine = list(Link.objects.filter(user=user, system=system))
        existing = Link.objects.filter(system=system, external_id=external_id).first()
        if existing:
            return Result(EXISTS if existing.user_id == user.pk else CONFLICT, existing)
        if rules.max_per_account is not None and len(mine) >= rules.max_per_account:
            return Result(OVER_LIMIT)
        try:
            with transaction.atomic():
                link = Link.objects.create(
                    user=user, system=system, external_id=external_id, external_name=external_name,
                    proof=proof, linked_by=linked_by, is_primary=not mine,
                )
        except IntegrityError:
            # Someone else linked the same old account between the check and the insert
            existing = Link.objects.get(system=system, external_id=external_id)
            return Result(EXISTS if existing.user_id == user.pk else CONFLICT, existing)
    return Result(CREATED, link)


def visible_links(client, user):
    """The account's links that this client is set up to see: the one rule for what an
    app is shown, at sign-in (userinfo) and when it asks by `sub` (the Link API)."""
    profile = ClientProfile.objects.filter(client=client).first()
    if not profile or not profile.visible_systems:
        return []
    return [
        link for link in Link.objects.filter(user=user, system__in=profile.visible_systems.keys())
        if link.is_primary or profile.visible_systems[link.system] != VISIBLE_PRIMARY
    ]


def links_visible_to(client, user):
    """The `links` claim for this client: only the systems it is set up to see."""
    return [link.as_claim() for link in visible_links(client, user)]
