from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from core.context_processors import _nav

from . import whats_new
from .guides import GUIDES, get_guide, render_guide


@login_required
def guide_list(request):
    return render(request, "helpcenter/list.html", {
        "guides": GUIDES,
        "announcements": whats_new.visible_to(_nav(request)),
    })


@login_required
@require_POST
def whats_new_seen(request):
    """The bell was opened: everything up to now is read. Returns nothing (the
    badge is removed in place)."""
    whats_new.mark_seen(request.user)
    return HttpResponse("")


@login_required
def guide_detail(request, slug):
    guide = get_guide(slug)
    if guide is None:
        raise Http404("No such guide")
    html, toc = render_guide(guide)
    return render(request, "helpcenter/guide.html", {
        "guide": guide, "body": html, "toc": toc,
    })
