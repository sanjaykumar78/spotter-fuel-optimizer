from django.urls import path

from routing.api.views import RouteOptimizationView

urlpatterns = [
    path("route/optimize/", RouteOptimizationView.as_view(), name="route-optimize"),
]
