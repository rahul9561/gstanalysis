from django.urls import path

from . import views

app_name = "gst_web"
urlpatterns = [
    path("", views.index, name="index"),
    path("analyse/", views.analyse, name="analyse"),
    path("results/<uuid:batch_id>/", views.results, name="results"),
    path("results/<uuid:batch_id>/<str:gstin>.<str:ext>", views.download, name="download"),
    path("api/analyse/", views.api_analyse, name="api_analyse"),
]
