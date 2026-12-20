from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register('stocks', views.StockViewSet)
router.register('mouvements', views.MouvementStockViewSet)
router.register('lots', views.LotViewSet)
router.register('transferts', views.TransfertViewSet)
router.register('inventaires', views.InventaireViewSet)
urlpatterns = router.urls
