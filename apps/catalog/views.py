from django.db.models import Q
from django.shortcuts import get_object_or_404, render

from .models import GalleryImage, Service, ServiceCategory

SORTS = {"popular": "name", "price_low": "price", "price_high": "-price", "name": "name"}


def service_list(request):
    qs = Service.objects.filter(is_active=True).select_related("category")
    cat = request.GET.get("category", "")
    q = request.GET.get("q", "").strip()[:80]
    sort = request.GET.get("sort", "name")
    if cat:
        qs = qs.filter(category__slug=cat)
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(description__icontains=q))
    qs = qs.order_by(SORTS.get(sort, "name"), "name")
    return render(request, "catalog/service_list.html", {
        "services": qs, "categories": ServiceCategory.objects.filter(services__is_active=True).distinct(),
        "active_category": cat, "q": q, "sort": sort})


def service_detail(request, slug):
    s = get_object_or_404(Service.objects.select_related("category"), slug=slug, is_active=True)
    related = Service.objects.filter(is_active=True, category=s.category).exclude(pk=s.pk)[:3]
    gallery = GalleryImage.objects.filter(is_published=True, category=s.category)[:4]
    return render(request, "catalog/service_detail.html", {"s": s, "related": related, "gallery": gallery})


def gallery(request):
    cat = request.GET.get("category", "")
    qs = GalleryImage.objects.filter(is_published=True).select_related("category")
    if cat:
        qs = qs.filter(category__slug=cat)
    cats = ServiceCategory.objects.filter(gallery_images__is_published=True).distinct()
    return render(request, "catalog/gallery.html", {"images": qs, "categories": cats, "active_category": cat})
