from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register('sessions', views.SessionCaisseViewSet)
router.register('ventes', views.VenteViewSet)
router.register('retours', views.RetourViewSet)

urlpatterns = [
    path('scan-sessions/', views.scan_session_create),
    path('scan-sessions/join/', views.scan_session_join),
    path('scan-sessions/actives/', views.scan_session_actives),
    path('scan-sessions/<str:code>/ping/', views.scan_session_ping),
    path('scan-sessions/<str:code>/quitter/', views.scan_session_quitter),
    path('scan-sessions/<str:code>/push/', views.scan_session_push),
    path('scan-sessions/<int:pk>/events/', views.scan_session_events),
    path('scan-sessions/<int:pk>/close/', views.scan_session_close),
    path('', include(router.urls)),
]
