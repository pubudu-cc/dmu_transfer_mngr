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
import pandas as pd
from django.db import connection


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


@api_view(["GET"])
def preview_job_output(request, job_id):
    try:
        job = TransferJob.objects.get(id=job_id)
    except TransferJob.DoesNotExist:
        raise Http404("Job not found")

    # Load config JSON
    config_path = job.config_file.path
    with open(config_path) as f:
        config = json.load(f)

    tables = config.get("tables", [])
    joins = config.get("joins", [])
    mappings = config.get("mappings", {})
    derived_columns = config.get("derived_columns", {})

    if not tables:
        return JsonResponse({"error": "No tables defined in config"}, status=400)

    try:
        # Step 1: Load each table into pandas DataFrame (limit rows for preview)
        dfs = {}
        for table in tables:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT * FROM {table} LIMIT 50"
                )  # load first 50 rows for preview
                columns = [col[0] for col in cursor.description]
                rows = cursor.fetchall()
                dfs[table] = pd.DataFrame(rows, columns=columns)

        # Step 2: Apply joins
        # Expecting joins in format: {"left": "table.column", "right": "table.column"}
        main_table = tables[0]
        df_merged = dfs[main_table]
        for join in joins:
            left_table_col = join["left"].split(".")
            right_table_col = join["right"].split(".")
            left_table, left_col = left_table_col[0], left_table_col[1]
            right_table, right_col = right_table_col[0], right_table_col[1]
            right_df = dfs[right_table]
            df_merged = pd.merge(
                df_merged, right_df, how="left", left_on=left_col, right_on=right_col
            )

        # Step 3: Apply derived columns
        # Example: "CompositeKey": "metadata.assay + '_' + metadata.measurement"
        for new_col, expr in derived_columns.items():
            # Replace table.column references with df_merged["column"]
            safe_expr = expr
            for table in tables:
                for col in dfs[table].columns:
                    safe_expr = safe_expr.replace(
                        f"{table}.{col}", f'df_merged["{col}"]'
                    )
            try:
                df_merged[new_col] = eval(safe_expr)
            except Exception:
                df_merged[new_col] = "Error in derived column"

        # Step 4: Rename columns according to mappings
        df_merged.rename(columns=mappings, inplace=True)

        # Step 5: Limit rows for preview
        df_preview = df_merged.head(20)

        return JsonResponse(
            {
                "columns": list(df_preview.columns),
                "rows": df_preview.to_dict(orient="records"),
            }
        )

    except Exception as e:
        return JsonResponse({"error": str(e)}, status=500)
