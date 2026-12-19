from django.contrib import admin
from django.urls import include, path

from routing.api.views import RouteOptimizationView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/optimize/", RouteOptimizationView.as_view(), name="route-optimize-short"),
    path("api/v1/", include("routing.api.urls")),
]
