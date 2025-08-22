from django.urls import path
from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("api/upload/", views.upload_config, name="upload_config"),
    path("api/jobs/", views.get_jobs, name="get_jobs"),
    path("api/jobs/<int:job_id>/status/", views.job_status, name="job_status"),
    path(
        "api/jobs/<int:job_id>/download/", views.download_output, name="download_output"
    ),
    path(
        "api/jobs/<int:job_id>/preview/",
        views.preview_job_output,
        name="preview_job_output",
    ),
]
