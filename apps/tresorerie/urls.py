from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register('comptes', views.CompteTresorerieViewSet)
router.register('mouvements', views.MouvementTresorerieViewSet)
router.register('depenses', views.DepenseViewSet)

urlpatterns = [
    path('tableau-bord/', views.tableau_bord_tresorerie),
    path('prevision/', views.prevision_tresorerie),
    path('', include(router.urls)),
]
