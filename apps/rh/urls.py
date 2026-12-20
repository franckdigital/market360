from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register('employes', views.EmployeViewSet)
router.register('plannings', views.PlanningViewSet)
router.register('presences', views.PresenceViewSet)
router.register('conges', views.CongeViewSet)
router.register('primes', views.PrimeViewSet)

urlpatterns = [
    path('performances/', views.performances),
    path('tableau-bord/', views.tableau_bord_rh),
    path('', include(router.urls)),
]
