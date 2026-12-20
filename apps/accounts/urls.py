from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView

from . import views

router = DefaultRouter()
router.register('users', views.UserViewSet)
router.register('roles', views.RoleViewSet)
router.register('connexions', views.LoginHistoryViewSet)
router.register('audit', views.AuditLogViewSet)

urlpatterns = [
    path('login/', views.login_view),
    path('mfa/verify/', views.mfa_verify_view),
    path('token/refresh/', TokenRefreshView.as_view()),
    path('logout/', views.logout_view),
    path('me/', views.me_view),
    path('change-password/', views.change_password_view),
    path('set-pin/', views.set_pin_view),
    path('mfa/setup/', views.mfa_setup_view),
    path('mfa/enable/', views.mfa_enable_view),
    path('mfa/disable/', views.mfa_disable_view),
    path('superviseur/verify/', views.supervisor_verify_view),
    path('permissions/', views.permissions_catalog_view),
    path('responsables/', views.responsables_view),
    path('autorisations-caisse/', views.autorisations_caisse_view),
    path('', include(router.urls)),
]
