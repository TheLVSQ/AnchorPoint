"""Registration: attendees reuse the primary contact's address unless unticked."""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Event, EventOccurrence, EventRegistrationAttendee


class SameAddressTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(
            title="VBS", summary="Kids week", description="Details", is_published=True,
        )
        EventOccurrence.objects.create(
            event=self.event,
            starts_at=timezone.now() + timedelta(days=2),
            ends_at=timezone.now() + timedelta(days=2, hours=2),
        )
        self.url = reverse("event_register", args=[self.event.registration_token])

    def _post(self, children):
        data = {
            "contact-first_name": "Taylor",
            "contact-last_name": "Reed",
            "contact-email": "taylor@example.com",
            "contact-phone": "555-555-0000",
            "contact-address_line1": "12 Harbor Rd",
            "contact-address_line2": "Apt 3",
            "contact-city": "Bolivar",
            "contact-state": "MO",
            "contact-postal_code": "65613",
            "contact-accept_liability": "on",
            "contact-liability_release_signature": "Taylor Reed",
            "attendee-TOTAL_FORMS": str(len(children)),
            "attendee-INITIAL_FORMS": "0",
            "attendee-MIN_NUM_FORMS": "1",
            "attendee-MAX_NUM_FORMS": "1000",
        }
        for i, child in enumerate(children):
            for key, value in child.items():
                data[f"attendee-{i}-{key}"] = value
        return self.client.post(self.url, data=data)

    def _attendee(self, first_name):
        return EventRegistrationAttendee.objects.get(first_name=first_name)

    def test_form_starts_with_box_ticked_and_address_hidden(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'name="attendee-0-same_address"')
        self.assertContains(response, "formset-item is-same-address")
        self.assertContains(response, "form-field--address")
        # The old one-shot JS copy box is gone.
        self.assertNotContains(response, 'data-copy-field="address"')

    def test_ticked_children_get_the_contacts_address(self):
        self._post([
            {"first_name": "Casey", "last_name": "Reed", "same_address": "on"},
            {"first_name": "Jordan", "last_name": "Reed", "same_address": "on"},
        ])
        for name in ("Casey", "Jordan"):
            child = self._attendee(name)
            self.assertEqual(
                (child.address_line1, child.address_line2, child.city, child.state, child.postal_code),
                ("12 Harbor Rd", "Apt 3", "Bolivar", "MO", "65613"),
            )

    def test_ticked_box_overrides_a_stale_address_sent_by_the_browser(self):
        self._post([{
            "first_name": "Casey", "last_name": "Reed", "same_address": "on",
            "address_line1": "Old address", "city": "Elsewhere",
        }])
        child = self._attendee("Casey")
        self.assertEqual(child.address_line1, "12 Harbor Rd")
        self.assertEqual(child.city, "Bolivar")

    def test_unticked_child_keeps_their_own_address(self):
        self._post([
            {"first_name": "Casey", "last_name": "Reed", "same_address": "on"},
            {"first_name": "Riley", "last_name": "Reed",
             "address_line1": "40 Dock St", "city": "Springfield", "state": "MO",
             "postal_code": "65801"},
        ])
        self.assertEqual(self._attendee("Casey").address_line1, "12 Harbor Rd")
        riley = self._attendee("Riley")
        self.assertEqual(riley.address_line1, "40 Dock St")
        self.assertEqual(riley.address_line2, "")
        self.assertEqual(riley.city, "Springfield")

    def test_blank_added_block_is_skipped_whether_ticked_or_not(self):
        response = self._post([
            {"first_name": "Casey", "last_name": "Reed", "same_address": "on"},
            {"same_address": "on", "emergency_contact_relationship": "Parent/Guardian"},
            {},  # unticked and empty
        ])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(EventRegistrationAttendee.objects.count(), 1)

    def test_errors_keep_an_unticked_box_unticked(self):
        response = self._post([
            {"first_name": "", "last_name": "Reed", "address_line1": "40 Dock St"},
        ])
        self.assertEqual(EventRegistrationAttendee.objects.count(), 0)
        self.assertNotContains(response, "formset-item is-same-address")
        self.assertContains(response, "40 Dock St")
