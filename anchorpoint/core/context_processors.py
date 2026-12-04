from .models import OrganizationSettings


def organization_settings(request):
    nav = _nav(request)
    return {
        "organization_settings": OrganizationSettings.load(),
        "family_flags_open": _family_flags_badge(request),
        "nav": nav,
        "cleanup_open": _cleanup_badge(request),
        "whats_new": _whats_new(request, nav),
    }


def _whats_new(request, nav):
    """The bell's announcements for this user (helpcenter/whats_new.py)."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return None
    from helpcenter.whats_new import for_bell
    return for_bell(user, nav)


# Longest prefix wins; values are the sidebar link keys.
_NAV_SECTIONS = [
    ("/families/review/", "family_review"),
    ("/families/cleanup/", "cleanup"),
    ("/people/", "people"),
    ("/families/", "families"),
    ("/groups/", "groups"),
    ("/checkin/", "checkin"),
    ("/events/manage/", "events"),
    ("/reports/", "reports"),
    ("/communications/", "messaging"),
    ("/users/", "users"),
    ("/permissions/", "permissions"),
    ("/settings/", "settings"),
    ("/profile/", "profile"),
    ("/help/", "help"),
    ("/serving/", "serving"),
    ("/plans/", "plans"),
    ("/songs/", "songs"),
]


def _nav(request):
    """What the sidebar may show this user (no links to pages that 403) and
    which section is active."""
    from core.permissions import (
        has_communications_access, is_admin, is_checkin_admin, is_staff_or_above,
    )
    user = getattr(request, "user", None)
    path = getattr(request, "path", "") or ""
    if path == "/":
        active = "dashboard"
    else:
        matches = [(len(prefix), key) for prefix, key in _NAV_SECTIONS if path.startswith(prefix)]
        active = max(matches)[1] if matches else ""  # longest prefix, whatever the list order
    if not user or not user.is_authenticated:
        return {"active": active}
    return {
        "active": active,
        "staff": is_staff_or_above(user),
        "checkin": is_checkin_admin(user),
        "comms": has_communications_access(user),
        "admin": is_admin(user),
        "serving": bool(getattr(getattr(user, "profile", None), "person_id", None)),
        "schedules": is_staff_or_above(user) or _leads_a_team(user),
        "songs": _manages_songs(user),
    }


def _leads_a_team(user):
    from scheduling.access import is_team_leader
    return is_team_leader(user)


def _manages_songs(user):
    from songs.access import can_manage_songs
    return can_manage_songs(user)


def _family_flags_badge(request):
    """Open family-safety flags, shown to alert recipients and admins only."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return 0
    from core.permissions import is_admin
    from households.family_flags import is_alert_recipient, open_flag_count
    if not (is_admin(user) or is_alert_recipient(user)):
        return 0
    return open_flag_count()


def _cleanup_badge(request):
    """Open data-cleanup findings (admins only)."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return 0
    from core.permissions import is_admin
    if not is_admin(user):
        return 0
    from households.hygiene import open_count
    return open_count()
