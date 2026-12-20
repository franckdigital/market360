from django.urls import path

from . import views

urlpatterns = [
    path('dashboard/', views.dashboard),
    path('bi/', views.bi),
    path('ventes-produits/', views.rapport_ventes_produits),
    path('rapport-ventes/', views.rapport_journalier),
    path('previsions/', views.previsions),
    path('previsions/<int:produit_id>/', views.prevision_produit),
    path('reapprovisionnement/', views.suggestions_reappro),
    path('anomalies/', views.anomalies),
    path('notifications/', views.notifications),
    path('notifications/lire/', views.notifications_lire),
    path('assistant/', views.assistant),
    path('sauvegardes/', views.sauvegardes),
]
