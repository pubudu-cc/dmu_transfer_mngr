from django.shortcuts import render
from django.http import JsonResponse, HttpResponse, Http404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status
import json
import os
from django.conf import settings
from .models import TransferJob
from .services import DataTransferService
import threading


def index(request):
    return render(request, "index.html")


@csrf_exempt
@api_view(["POST"])
def upload_config(request):
    if "config_file" not in request.FILES:
        return Response(
            {"error": "No config file provided"}, status=status.HTTP_400_BAD_REQUEST
        )

    config_file = request.FILES["config_file"]

    # Validate JSON
    try:
        content = config_file.read().decode("utf-8")
        json.loads(content)
        config_file.seek(0)  # Reset file pointer
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        return Response(
            {"error": "Invalid JSON file"}, status=status.HTTP_400_BAD_REQUEST
        )

    # Create transfer job
    job = TransferJob.objects.create(config_file=config_file)

    # Start transfer processing in background
    def run_transfer():
        service = DataTransferService(job.id)
        service.run_extraction()

    thread = threading.Thread(target=run_transfer)
    thread.daemon = True
    thread.start()

    return Response(
        {
            "job_id": job.id,
            "message": "Config uploaded successfully. Transfer started.",
            "status": job.status,
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(["GET"])
def get_jobs(request):
    jobs = TransferJob.objects.all()[:10]  # Last 10 jobs
    jobs_data = []

    for job in jobs:
        jobs_data.append(
            {
                "id": job.id,
                "status": job.status,
                "created_at": job.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                "completed_at": job.completed_at.strftime("%Y-%m-%d %H:%M:%S")
                if job.completed_at
                else None,
                "output_filename": job.output_filename,
                "error_message": job.error_message,
            }
        )

    return Response({"jobs": jobs_data})


@api_view(["GET"])
def job_status(request, job_id):
    try:
        job = TransferJob.objects.get(id=job_id)
        return Response(
            {
                "id": job.id,
                "status": job.status,
                "output_filename": job.output_filename,
                "error_message": job.error_message,
            }
        )
    except TransferJob.DoesNotExist:
        return Response({"error": "Job not found"}, status=status.HTTP_404_NOT_FOUND)


def download_output(request, job_id):
    try:
        job = TransferJob.objects.get(id=job_id)
        if not job.output_file or job.status != "completed":
            raise Http404("Output file not available")

        file_path = os.path.join(settings.MEDIA_ROOT, job.output_file)
        if not os.path.exists(file_path):
            raise Http404("Output file not found")

        with open(file_path, "rb") as f:
            response = HttpResponse(f.read(), content_type="text/csv")
            response["Content-Disposition"] = (
                f'attachment; filename="{job.output_filename}"'
            )
            return response
    except TransferJob.DoesNotExist:
        raise Http404("Job not found")
