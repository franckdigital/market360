from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register('magasins', views.MagasinViewSet)
router.register('taxes', views.TaxeViewSet)
router.register('caisses', views.CaisseViewSet)

urlpatterns = [
    path('parametres/', views.parametres_view),
    path('', include(router.urls)),
]
