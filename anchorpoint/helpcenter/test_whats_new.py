from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from people.models import Person

from . import whats_new
from .guides import get_guide
from .whats_new import ANNOUNCEMENTS, Announcement

NAV_KEYS = {"staff", "checkin", "comms", "admin", "serving", "schedules", "songs"}

TODAY = timezone.localdate()
FAKE = [
    Announcement(TODAY - timedelta(days=1), "Everyone feature", "For all.", "serving"),
    Announcement(TODAY - timedelta(days=2), "Staff feature", "Staff only.", "scheduling",
                 audience="staff"),
    Announcement(TODAY - timedelta(days=3), "Serving feature", "Volunteers.", "serving",
                 audience="serving"),
]


def make_user(username, role=UserProfile.Role.TEAM_MEMBER, person=False, joined_days_ago=30):
    user = User.objects.create_user(username, password="x")
    user.date_joined = timezone.now() - timedelta(days=joined_days_ago)
    user.save(update_fields=["date_joined"])
    profile = user.profile
    profile.role = role
    if person:
        profile.person = Person.objects.create(first_name=username, last_name="Test")
    profile.save()
    return user


class AnnouncementRegistryTests(TestCase):
    def test_every_announcement_links_a_real_guide_and_audience(self):
        for item in ANNOUNCEMENTS:
            self.assertIsNotNone(get_guide(item.guide), f"{item.title}: no guide {item.guide!r}")
            self.assertTrue(item.audience is None or item.audience in NAV_KEYS, item.title)
            self.assertTrue(item.summary)


@mock.patch.object(whats_new, "ANNOUNCEMENTS", FAKE)
class BellTests(TestCase):
    def bell(self, user):
        self.client.force_login(user)
        return self.client.get(reverse("dashboard")).context["whats_new"]

    def titles(self, bell):
        return [item.title for item, _ in bell["items"]]

    def test_staff_sees_staff_and_everyone_items_all_unread(self):
        bell = self.bell(make_user("staff", role=UserProfile.Role.STAFF))
        self.assertEqual(self.titles(bell), ["Everyone feature", "Staff feature"])
        self.assertEqual(bell["unread"], 2)

    def test_team_member_never_sees_staff_items(self):
        bell = self.bell(make_user("tm", person=True))
        self.assertEqual(self.titles(bell), ["Everyone feature", "Serving feature"])

    def test_new_login_has_nothing_unread(self):
        bell = self.bell(make_user("fresh", role=UserProfile.Role.STAFF, joined_days_ago=0))
        self.assertEqual(bell["unread"], 0)
        self.assertEqual(len(bell["items"]), 2)  # still listed, just not "New"

    def test_badge_and_link_to_guide_render(self):
        self.client.force_login(make_user("staff", role=UserProfile.Role.STAFF))
        resp = self.client.get(reverse("dashboard"))
        self.assertContains(resp, 'class="bell__badge"', count=2)  # sidebar + top bar
        self.assertContains(resp, reverse("help:guide", args=["scheduling"]))
        self.assertContains(resp, reverse("help:whats_new_seen"))

    def test_opening_the_bell_marks_everything_read(self):
        user = make_user("staff", role=UserProfile.Role.STAFF)
        self.client.force_login(user)
        resp = self.client.post(reverse("help:whats_new_seen"))
        self.assertEqual(resp.status_code, 200)
        user.profile.refresh_from_db()
        self.assertIsNotNone(user.profile.whats_new_seen_at)
        resp = self.client.get(reverse("dashboard"))
        self.assertEqual(resp.context["whats_new"]["unread"], 0)
        self.assertNotContains(resp, 'class="bell__badge"')
        # Nothing to mark, so the bell no longer posts.
        self.assertNotContains(resp, reverse("help:whats_new_seen"))

    def test_newer_announcement_after_seen_is_unread_again(self):
        user = make_user("staff", role=UserProfile.Role.STAFF)
        user.profile.whats_new_seen_at = timezone.make_aware(
            datetime.combine(TODAY - timedelta(days=2), datetime.min.time())
        )
        user.profile.save()
        bell = self.bell(user)
        self.assertEqual([t for (a, new) in bell["items"] if new for t in [a.title]],
                         ["Everyone feature"])

    def test_seen_needs_post_and_login(self):
        resp = self.client.post(reverse("help:whats_new_seen"))
        self.assertEqual(resp.status_code, 302)
        self.client.force_login(make_user("staff", role=UserProfile.Role.STAFF))
        self.assertEqual(self.client.get(reverse("help:whats_new_seen")).status_code, 405)

    def test_help_page_lists_whats_new_for_this_user(self):
        self.client.force_login(make_user("tm", person=True))
        resp = self.client.get(reverse("help:list"))
        self.assertContains(resp, 'id="whats-new"')
        self.assertContains(resp, "Serving feature", count=3)  # both bells + page
        self.assertNotContains(resp, "Staff feature")

    def test_public_pages_have_no_bell(self):
        resp = self.client.get(reverse("events:public_list"))
        self.assertNotContains(resp, "bell__button")
