from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register('commandes', views.CommandeViewSet)

urlpatterns = [
    path('public/boutique/', views.boutique),
    path('public/commander/', views.commander),
    path('public/suivi/<str:numero>/', views.suivi),
    path('public/suivi/<str:numero>/simuler-paiement/', views.simuler_paiement),
    path('', include(router.urls)),
]
