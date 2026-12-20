from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register('comptes', views.CompteComptableViewSet)
router.register('journaux', views.JournalViewSet)
router.register('exercices', views.ExerciceViewSet)
router.register('ecritures', views.EcritureViewSet)

urlpatterns = [
    path('balance/', views.balance),
    path('grand-livre/', views.grand_livre),
    path('compte-resultat/', views.compte_resultat),
    path('bilan/', views.bilan),
    path('tva/', views.declaration_tva),
    path('tableau-bord/', views.tableau_bord_compta),
    path('', include(router.urls)),
]
