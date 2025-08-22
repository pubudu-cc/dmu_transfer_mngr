from django.db import models
from django.utils import timezone
import os


class TransferJob(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("processing", "Processing"),
        ("completed", "Completed"),
        ("failed", "Failed"),
    ]

    config_file = models.FileField(upload_to="uploads/configs/")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    output_file = models.CharField(max_length=255, blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(blank=True, null=True)
    error_message = models.TextField(blank=True, null=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Transfer Job {self.id} - {self.status}"

    @property
    def output_filename(self):
        if self.output_file:
            return os.path.basename(self.output_file)
        return None
