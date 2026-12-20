from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register('operateurs', views.OperateurViewSet)
router.register('transactions', views.TransactionViewSet)
router.register('reversements', views.ReversementViewSet)
router.register('releves', views.ReleveViewSet)

urlpatterns = [
    path('webhook/<str:operateur>/', views.webhook),
    path('rapprochement/', views.rapprochement),
    path('', include(router.urls)),
]
