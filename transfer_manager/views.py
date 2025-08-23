from django.shortcuts import render
from django.http import JsonResponse, HttpResponse, Http404
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status
from django.conf import settings
from .models import TransferJob
from .services import DataTransferService
import os
import threading
import json
import pandas as pd
import logging

logger = logging.getLogger(__name__)


def index(request):
    return render(request, "index.html")


@api_view(["POST"])
def upload_config(request):
    if "config_file" not in request.FILES:
        return Response(
            {"error": "No config file provided"}, status=status.HTTP_400_BAD_REQUEST
        )

    config_file = request.FILES["config_file"]

    # Validate JSON quickly
    try:
        content = config_file.read().decode("utf-8")
        json.loads(content)
        config_file.seek(0)
    except Exception:
        return Response(
            {"error": "Invalid JSON file"}, status=status.HTTP_400_BAD_REQUEST
        )

    # Create job
    job = TransferJob.objects.create(config_file=config_file)

    # Background worker
    def worker(job_id: int):
        svc = DataTransferService(job_id)
        svc.run_extraction()

    thread = threading.Thread(target=worker, args=(job.id,), daemon=True)
    thread.start()

    return Response(
        {
            "job_id": job.id,
            "message": "Config uploaded. Transfer started.",
            "status": job.status,
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(["GET"])
def get_jobs(request):
    jobs = TransferJob.objects.all()[:10]
    data = []
    for j in jobs:
        data.append(
            {
                "id": j.id,
                "status": j.status,
                "created_at": j.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                "completed_at": j.completed_at.strftime("%Y-%m-%d %H:%M:%S")
                if j.completed_at
                else None,
                "output_filename": j.output_filename,
                "error_message": j.error_message,
            }
        )
    return Response({"jobs": data})


@api_view(["GET"])
def job_status(request, job_id):
    try:
        job = TransferJob.objects.get(id=job_id)
    except TransferJob.DoesNotExist:
        return Response({"error": "Job not found"}, status=404)

    return Response(
        {
            "id": job.id,
            "status": job.status,
            "output_filename": job.output_filename,
            "error_message": job.error_message,
        }
    )


def download_output(request, job_id):
    try:
        job = TransferJob.objects.get(id=job_id)
    except TransferJob.DoesNotExist:
        raise Http404("Job not found")

    if not job.output_file or job.status != "completed":
        raise Http404("Output file not available")

    file_path = os.path.join(settings.MEDIA_ROOT, job.output_file)
    if not os.path.exists(file_path):
        raise Http404("Output file not found")

    with open(file_path, "rb") as f:
        resp = HttpResponse(f.read(), content_type="text/csv")
        resp["Content-Disposition"] = f'attachment; filename="{job.output_filename}"'
        return resp


# ===== New: Preview built from DB directly (no CSV) =====
def preview_job_output(request, job_id):
    try:
        svc = DataTransferService(job_id)
        limit = int(request.GET.get("limit", 20))
        df = svc.preview_dataframe(limit=limit)

        return JsonResponse(
            {"columns": list(df.columns), "rows": df.to_dict(orient="records")}
        )
    except TransferJob.DoesNotExist:
        return JsonResponse({"error": "Job not found"}, status=404)
    except Exception as e:
        logger.exception("Preview failed for job %s", job_id)
        return JsonResponse({"error": str(e)}, status=400)
