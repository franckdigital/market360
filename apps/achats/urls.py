from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register('fournisseurs', views.FournisseurViewSet)
router.register('commandes', views.BonCommandeViewSet)
router.register('receptions', views.ReceptionViewSet)
router.register('factures', views.FactureFournisseurViewSet)
urlpatterns = router.urls
