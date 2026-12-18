from django.conf import settings

from .models import BusinessSettings


def business(request):
    return {
        "biz": BusinessSettings.load(),
        "CURRENCY": settings.CURRENCY_SYMBOL,
        "GOOGLE_MAPS_API_KEY": settings.GOOGLE_MAPS_API_KEY,
    }
