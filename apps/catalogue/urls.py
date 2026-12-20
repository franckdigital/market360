from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register('produits', views.ProduitViewSet, basename='produit')
router.register('categories', views.CategorieViewSet, basename='categorie')
router.register('marques', views.MarqueViewSet)
router.register('unites', views.UniteViewSet)
router.register('codes-barres', views.CodeBarreViewSet)
router.register('prix-magasins', views.PrixMagasinViewSet)
router.register('historique-prix', views.HistoriquePrixViewSet)
urlpatterns = router.urls
