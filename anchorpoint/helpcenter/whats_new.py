"""What's new: short announcements of new features, shown under the bell.

To announce a feature, add an ``Announcement`` to the top of ``ANNOUNCEMENTS``
when it ships. Every announcement links to a help guide (``guide`` = a slug in
``helpcenter/guides.py``; a test fails if it doesn't exist), so write the guide
first.

``audience`` is a key of the sidebar's ``nav`` dict (``core/context_processors``):
"staff", "checkin", "comms", "admin", "serving", "schedules", "songs". Only
people who can use the feature see it. ``None`` = every login.

Unread = dated after the user last opened the bell (or after their account was
made, so a new login isn't greeted with old news). So date an announcement the
day it deploys, and bump the date if the deploy slips: anyone who opened the
bell after the date you wrote would never see it as new.
"""

from dataclasses import dataclass
from datetime import date

from django.utils import timezone

from .guides import get_guide

# How many announcements the bell lists (newest first). /help/ lists them all.
BELL_LIMIT = 5


@dataclass(frozen=True)
class Announcement:
    date: date
    title: str
    summary: str
    guide: str
    audience: str | None = None

    @property
    def guide_title(self):
        return get_guide(self.guide).title


ANNOUNCEMENTS = [
    Announcement(
        date=date(2026, 11, 2),
        title="Schedule volunteers in AnchorPoint",
        summary="Build a service's schedule, see who's away or already serving, and send "
                "people their dates to accept or decline by email.",
        guide="scheduling",
        audience="schedules",
    ),
    Announcement(
        date=date(2026, 11, 2),
        title="Your serving schedule",
        summary="See the dates you're asked to serve, accept or decline them, and set the "
                "weeks you serve and the dates you're away.",
        guide="serving",
        audience="serving",
    ),
]


def visible_to(nav):
    """Announcements this user can use, newest first. ``nav`` is the sidebar dict."""
    shown = [a for a in ANNOUNCEMENTS if a.audience is None or nav.get(a.audience)]
    return sorted(shown, key=lambda a: a.date, reverse=True)


def seen_since(user):
    """The date after which announcements count as unread for this user."""
    profile = getattr(user, "profile", None)
    seen = getattr(profile, "whats_new_seen_at", None) or user.date_joined
    return timezone.localdate(seen)


def for_bell(user, nav):
    """What the bell shows: ``{"items": [(announcement, is_new), ...], "unread": n}``."""
    since = seen_since(user)
    items = [(a, a.date > since) for a in visible_to(nav)]
    return {
        "items": items[:BELL_LIMIT],
        "unread": sum(1 for _, is_new in items if is_new),
    }


def mark_seen(user):
    profile = user.profile
    profile.whats_new_seen_at = timezone.now()
    profile.save(update_fields=["whats_new_seen_at"])
