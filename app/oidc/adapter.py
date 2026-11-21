from django.conf import settings

from allauth.idp.oidc.adapter import DefaultOIDCAdapter


class ArgonauthOIDCAdapter(DefaultOIDCAdapter):
    """What Argonauth tells an app about an account (mellon-plan 02, "What Apps Are Told")."""

    scope_display = {
        **DefaultOIDCAdapter.scope_display,
        "links": "View the older accounts you have connected",
    }

    def get_issuer(self):
        # A constant, never derived from the request's Host header
        return settings.SITE_URL

    def get_claims(self, purpose, user, client, scopes, email=None, **kwargs):
        claims = super().get_claims(purpose, user, client, scopes, email=email, **kwargs)
        if "profile" in scopes:
            claims["display_name"] = user.display_name
            claims["name"] = user.display_name
            claims["locale"] = user.language
        # Links go in the userinfo response only, never in the ID token
        if purpose == "userinfo" and "links" in scopes:
            from links.services import links_visible_to

            claims["links"] = links_visible_to(client, user)
        return claims
