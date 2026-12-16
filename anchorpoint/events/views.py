from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, F, Max, Min, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.http import HttpResponse, JsonResponse
from django.utils.cache import patch_cache_control
from django.views.decorators.http import require_GET
from django.utils import timezone

import io

from core.permissions import is_staff_or_above, staff_required
from core.csv_safe import SafeCsvWriter
from core.net import client_ip
from core.ratelimit import too_many
from households import membership
from people.models import Person

from .forms import (
    ADDRESS_FIELDS,
    EventForm,
    EventOccurrenceFormSet,
    EventPhotoFormSet,
    EventRegistrationAttendeeFormSet,
    EventRegistrationContactForm,
    RegistrationMatchForm,
)
from . import feeds
from .models import Event, EventRegistration, EventRegistrationAttendee
from .services import (
    create_person_from_attendee,
    ensure_event_group,
    find_guardian,
    headcounts,
    mark_attendee_matched,
    match_registration_attendees,
)


def _has_valid_occurrence(formset):
    for subform in formset.forms:
        cleaned = getattr(subform, "cleaned_data", None)
        if not cleaned:
            continue
        if cleaned.get("DELETE"):
            continue
        if cleaned.get("starts_at"):
            return True
    return False


@staff_required
def event_manage_list(request):
    # One query: next upcoming start + registration count per event (the old
    # template did both per row). Upcoming first by date, then unscheduled/past.
    now = timezone.now()
    events = (
        Event.objects.annotate(
            next_start=Min("occurrences__starts_at", filter=Q(occurrences__starts_at__gte=now)),
            last_start=Max("occurrences__starts_at"),
            registration_count=Count("registrations", distinct=True),
        )
        .order_by(F("next_start").asc(nulls_last=True), F("last_start").desc(nulls_last=True), "title")
    )
    events = list(events)
    counts = headcounts(e.pk for e in events)
    for event in events:
        event.headcount = counts[event.pk]
    pending_match_count = 0
    show_match_queue = is_staff_or_above(request.user)
    if show_match_queue:
        pending_match_count = EventRegistrationAttendee.objects.filter(
            match_status=EventRegistrationAttendee.MATCH_STATUS_PENDING
        ).count()
    context = {
        "events": events,
        "now": now,
        "show_match_queue": show_match_queue,
        "pending_match_count": pending_match_count,
    }
    return render(request, "events/manage/event_list.html", context)


@staff_required
@transaction.atomic
def event_create(request):
    event = Event(created_by=request.user)
    if request.method == "POST":
        form = EventForm(request.POST, request.FILES, instance=event)
        occurrence_formset = EventOccurrenceFormSet(
            request.POST, prefix="occurrence", instance=event
        )
        photo_formset = EventPhotoFormSet(
            request.POST, request.FILES, prefix="photo", instance=event
        )
        form_valid = form.is_valid()
        occurrence_valid = occurrence_formset.is_valid()
        photo_valid = photo_formset.is_valid()
        if occurrence_valid and not _has_valid_occurrence(occurrence_formset):
            occurrence_valid = False
            occurrence_formset._non_form_errors = occurrence_formset.error_class(
                ["Add at least one schedule entry."]
            )
        if form_valid and occurrence_valid and photo_valid:
            event = form.save()
            occurrence_formset.instance = event
            photo_formset.instance = event
            occurrence_formset.save()
            photo_formset.save()
            messages.success(request, "Event created successfully.")
            return redirect("events:manage_list")
        messages.error(request, "Please fix the errors below.")
    else:
        form = EventForm(instance=event)
        occurrence_formset = EventOccurrenceFormSet(
            prefix="occurrence", instance=event
        )
        photo_formset = EventPhotoFormSet(prefix="photo", instance=event)

    context = {
        "form": form,
        "occurrence_formset": occurrence_formset,
        "photo_formset": photo_formset,
        "event": None,
    }
    return render(request, "events/manage/event_form.html", context)


@staff_required
@transaction.atomic
def event_edit(request, pk):
    event = get_object_or_404(Event, pk=pk)
    if request.method == "POST":
        form = EventForm(request.POST, request.FILES, instance=event)
        occurrence_formset = EventOccurrenceFormSet(
            request.POST, prefix="occurrence", instance=event
        )
        photo_formset = EventPhotoFormSet(
            request.POST, request.FILES, prefix="photo", instance=event
        )
        form_valid = form.is_valid()
        occurrence_valid = occurrence_formset.is_valid()
        photo_valid = photo_formset.is_valid()
        if occurrence_valid and not _has_valid_occurrence(occurrence_formset):
            occurrence_valid = False
            occurrence_formset._non_form_errors = occurrence_formset.error_class(
                ["Add at least one schedule entry."]
            )
        if form_valid and occurrence_valid and photo_valid:
            form.save()
            occurrence_formset.save()
            photo_formset.save()
            messages.success(request, "Event updated successfully.")
            return redirect("events:manage_list")
        messages.error(request, "Please fix the errors below.")
    else:
        form = EventForm(instance=event)
        occurrence_formset = EventOccurrenceFormSet(
            prefix="occurrence", instance=event
        )
        photo_formset = EventPhotoFormSet(prefix="photo", instance=event)

    context = {
        "form": form,
        "occurrence_formset": occurrence_formset,
        "photo_formset": photo_formset,
        "event": event,
    }
    return render(request, "events/manage/event_form.html", context)


@staff_required
def event_registrations(request, pk):
    event = get_object_or_404(Event, pk=pk)
    registrations = event.registrations.prefetch_related("attendees").order_by("-created_at")
    return render(
        request,
        "events/manage/event_registrations.html",
        {"event": event, "registrations": registrations},
    )


@staff_required
def event_roster(request, pk):
    event = get_object_or_404(
        Event.objects.prefetch_related("registration_attendees__person"), pk=pk
    )
    group = ensure_event_group(event)
    attendees = event.registration_attendees.select_related("person").order_by(
        "last_name", "first_name"
    )
    return render(
        request,
        "events/manage/event_roster.html",
        {
            "event": event,
            "attendees": attendees,
            "group": group,
        },
    )


@staff_required
def event_roster_export(request, pk):
    event = get_object_or_404(
        Event.objects.prefetch_related("registration_attendees__person"), pk=pk
    )
    attendees = event.registration_attendees.select_related("person").order_by(
        "last_name", "first_name"
    )
    buffer = io.StringIO()
    writer = SafeCsvWriter(buffer)
    writer.writerow(
        [
            "Event",
            "Full Name",
            "Email",
            "Phone",
            "Is Minor",
            "Guardian Name",
            "Guardian Email",
            "Emergency Contact",
            "Liability Signed",
            "Media Signed",
            "Match Status",
            "Matched Person ID",
        ]
    )
    for attendee in attendees:
        writer.writerow(
            [
                event.title,
                attendee.full_name,
                attendee.email or "",
                attendee.phone or "",
                "Yes" if attendee.is_minor else "No",
                attendee.parent_guardian_name or "",
                attendee.parent_guardian_email or "",
                attendee.emergency_contact_name or "",
                "Yes" if attendee.registration.liability_release_accepted_at else "No",
                "Yes" if attendee.registration.media_release_accepted_at else "No",
                attendee.get_match_status_display(),
                attendee.person_id or "",
            ]
        )
    buffer.seek(0)
    response = HttpResponse(
        buffer.getvalue(),
        content_type="text/csv",
    )
    response["Content-Disposition"] = (
        f'attachment; filename="event-roster-{event.pk}.csv"'
    )
    return response


def _org_name():
    from core.models import OrganizationSettings

    return OrganizationSettings.load().name or "Events"


@require_GET
def public_events_feed_json(request):
    """Upcoming published events for the church website (built at deploy time)."""
    response = JsonResponse({"events": feeds.feed_items(request.build_absolute_uri)})
    patch_cache_control(response, public=True, max_age=300)
    return response


@require_GET
def public_events_feed_ics(request):
    """The same events as an iCalendar feed people can subscribe to."""
    body = feeds.ics_calendar(request.build_absolute_uri, _org_name())
    response = HttpResponse(body, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = 'inline; filename="events.ics"'
    patch_cache_control(response, public=True, max_age=300)
    return response


def public_event_list(request):
    if settings.WEBSITE_URL:
        # The church website is the public face for events; Anchorpoint stays internal.
        return redirect(f"{settings.WEBSITE_URL}/events/")
    # Next *upcoming* start (a plain Min would pick a past occurrence of a
    # recurring event and show/sort it by an old date).
    events = (
        Event.objects.upcoming()
        .annotate(next_start=Min("occurrences__starts_at",
                                 filter=Q(occurrences__starts_at__gte=timezone.now())))
        .prefetch_related("photos")
        .order_by("next_start")
    )
    context = {"events": events}
    return render(request, "events/public/event_list.html", context)


def public_event_detail(request, slug):
    if settings.WEBSITE_URL:
        return redirect(f"{settings.WEBSITE_URL}/events/{slug}/")
    event = get_object_or_404(
        Event.objects.published()
        .prefetch_related("occurrences", "photos"),
        slug=slug,
    )
    upcoming_occurrences = event.upcoming_occurrences()
    return render(
        request,
        "events/public/event_detail.html",
        {
            "event": event,
            "occurrences": upcoming_occurrences,
            "can_register": event.can_register(),
        },
    )


@staff_required
def event_registration_queue(request):
    attendees = (
        EventRegistrationAttendee.objects.select_related("event", "registration")
        .filter(match_status=EventRegistrationAttendee.MATCH_STATUS_PENDING)
        .order_by("registration__created_at")
    )
    bound = None
    if request.method == "POST":
        attendee = get_object_or_404(
            EventRegistrationAttendee, pk=request.POST.get("attendee_id")
        )
        form = RegistrationMatchForm(
            attendee, request.POST, auto_id=f"id_%s_{attendee.pk}"
        )
        bound = form
        if form.is_valid():
            action = form.cleaned_data["action"]
            notes = form.cleaned_data.get("notes") or ""
            if action == RegistrationMatchForm.ACTION_ASSIGN:
                person = form.cleaned_data["person"]
                mark_attendee_matched(
                    attendee,
                    person,
                    matched_by=request.user,
                    notes=notes,
                )
                if attendee.is_minor:
                    guardian = find_guardian(attendee)
                    if guardian:
                        membership.link_guardian(
                            guardian, person, registration=attendee.registration
                        )
                messages.success(
                    request,
                    f"Linked {attendee.full_name} to {person}.",
                )
            elif action == RegistrationMatchForm.ACTION_CREATE:
                person = create_person_from_attendee(attendee)
                mark_attendee_matched(
                    attendee,
                    person,
                    matched_by=request.user,
                    notes=notes,
                )
                if attendee.is_minor:
                    guardian = find_guardian(attendee)
                    if guardian:
                        membership.link_guardian(
                            guardian, person, registration=attendee.registration
                        )
                messages.success(
                    request,
                    f"Created new person for {attendee.full_name}.",
                )
            else:
                attendee.match_status = (
                    EventRegistrationAttendee.MATCH_STATUS_DISMISSED
                )
                attendee.matched_by = request.user
                attendee.matched_at = timezone.now()
                attendee.match_notes = notes
                attendee.save(
                    update_fields=[
                        "match_status",
                        "matched_by",
                        "matched_at",
                        "match_notes",
                        "updated_at",
                    ]
                )
                messages.info(
                    request,
                    f"Dismissed {attendee.full_name} for now.",
                )
            return redirect("events:registration_queue")
        else:
            messages.error(request, "Please fix the errors below.")

    # Keep the submitted form (with its errors) for the attendee that failed validation.
    attendee_forms = [
        (
            attendee,
            bound
            if bound and bound.attendee.pk == attendee.pk
            else RegistrationMatchForm(attendee, auto_id=f"id_%s_{attendee.pk}"),
        )
        for attendee in attendees
    ]
    return render(
        request,
        "events/manage/registration_queue.html",
        {"attendee_forms": attendee_forms},
    )


def _embed_origin():
    """Origin allowed to frame the sign-up form (scheme://host[:port] of WEBSITE_URL)."""
    parts = urlsplit(settings.WEBSITE_URL)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""


def _render_register(request, context):
    """Render the sign-up page, or its frameless embed for the church website (?embed=1)."""
    embed = request.GET.get("embed") == "1"
    origin = _embed_origin()
    context = {
        **context,
        "embed": embed,
        "embed_origin": origin,
        "address_fields": ADDRESS_FIELDS,
        "base_template": "events/public/embed_base.html" if embed else "base.html",
    }
    response = render(request, "events/public/event_register.html", context)
    if embed:
        # Only the church website may frame it; everyone else still gets DENY.
        if origin:
            response.xframe_options_exempt = True
            response["Content-Security-Policy"] = f"frame-ancestors {origin}"
    return response


@transaction.atomic
def public_event_register(request, registration_token):
    event = get_object_or_404(
        Event.objects.published()
        .prefetch_related("occurrences"),
        registration_token=registration_token,
    )
    liability_doc_url, liability_doc_name = event.liability_release_link()
    media_doc_url, media_doc_name = event.media_release_link()
    submitted = False
    registration_closed = False
    if not event.can_register():
        registration_closed = True
        return _render_register(
            request,
            {
                "event": event,
                "form": None,
                "submitted": submitted,
                "registration_closed": True,
            },
        )

    form = None
    attendee_formset = None
    if request.method == "POST" and not registration_closed:
        form = EventRegistrationContactForm(request.POST, prefix="contact")
        attendee_formset = EventRegistrationAttendeeFormSet(
            request.POST, prefix="attendee",
            form_kwargs={"require_details": event.require_attendee_details},
        )
        ip = client_ip(request) or "unknown"
        if request.POST.get("website"):
            # Honeypot: humans never see this field; bots fill every input.
            # Pretend success so the bot learns nothing, and save/send nothing.
            submitted = True
            form = None
            attendee_formset = None
        elif too_many(f"evt-reg:{ip}", limit=8, window_seconds=600):
            # Blunt junk-registration / email-amplification abuse from one source.
            messages.error(
                request,
                "Too many registration attempts. Please wait a few minutes and try again.",
            )
        elif form.is_valid() and attendee_formset.is_valid():
            registration = form.save(commit=False)
            registration.event = event
            attendee_count = 0
            attendees_to_save = []
            for attendee_form in attendee_formset:
                data = attendee_form.cleaned_data
                if not data:
                    continue
                attendee = attendee_form.save(commit=False)
                if data.get("same_address"):
                    # Always the contact's current address, whatever the browser sent.
                    for field in ADDRESS_FIELDS:
                        setattr(attendee, field, getattr(registration, field))
                attendee_count += 1
                attendees_to_save.append(attendee)
            registration.number_of_attendees = attendee_count
            ip_address = client_ip(request)
            user_agent = request.META.get("HTTP_USER_AGENT", "")
            form.apply_release_metadata(registration, ip_address, user_agent)
            registration.save()
            for attendee in attendees_to_save:
                attendee.registration = registration
                attendee.event = event
                attendee.save()
            match_registration_attendees(registration)
            # Send confirmation to registrant and notify staff
            from core.email_service import (
                send_registration_confirmation,
                send_staff_registration_notification,
            )
            send_registration_confirmation(registration)
            send_staff_registration_notification(registration)
            submitted = True
            form = None
            attendee_formset = None
        else:
            messages.error(
                request,
                "Please fix the errors below before submitting.",
            )
    elif not registration_closed:
        form = EventRegistrationContactForm(prefix="contact")
        attendee_formset = EventRegistrationAttendeeFormSet(
            prefix="attendee",
            form_kwargs={"require_details": event.require_attendee_details},
        )

    return _render_register(
        request,
        {
            "event": event,
            "form": form,
            "attendee_formset": attendee_formset,
            "submitted": submitted,
            "registration_closed": registration_closed,
            "liability_doc_url": liability_doc_url,
            "liability_doc_name": liability_doc_name,
            "media_doc_url": media_doc_url,
            "media_doc_name": media_doc_name,
        },
    )
