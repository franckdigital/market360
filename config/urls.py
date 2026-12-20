from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path


def health(request):
    return JsonResponse({'status': 'ok', 'application': 'Market360'})


api = [
    path('health/', health),
    path('auth/', include('apps.accounts.urls')),
    path('organisation/', include('apps.organisation.urls')),
    path('catalogue/', include('apps.catalogue.urls')),
    path('achats/', include('apps.achats.urls')),
    path('stocks/', include('apps.stocks.urls')),
    path('ventes/', include('apps.ventes.urls')),
    path('paiements/', include('apps.paiements.urls')),
    path('clients/', include('apps.clients.urls')),
    path('promotions/', include('apps.promotions.urls')),
    path('tresorerie/', include('apps.tresorerie.urls')),
    path('comptabilite/', include('apps.comptabilite.urls')),
    path('rh/', include('apps.rh.urls')),
    path('logistique/', include('apps.logistique.urls')),
    path('reporting/', include('apps.reporting.urls')),
    path('ecommerce/', include('apps.ecommerce.urls')),
]

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include(api)),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

admin.site.site_header = 'Market360 — Administration technique'
admin.site.site_title = 'Market360'
