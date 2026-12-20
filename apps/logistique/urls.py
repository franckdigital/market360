from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register('emplacements', views.EmplacementViewSet)
router.register('transporteurs', views.TransporteurViewSet)
router.register('livraisons', views.LivraisonViewSet)
router.register('pertes', views.PerteViewSet)
router.register('retours-fournisseurs', views.RetourFournisseurViewSet)

urlpatterns = [
    path('tableau-bord/', views.tableau_bord_logistique),
    path('', include(router.urls)),
]
