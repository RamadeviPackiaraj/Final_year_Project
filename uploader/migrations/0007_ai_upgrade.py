# Generated manually for AI-powered secure file manager upgrade.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def create_profiles(apps, schema_editor):
    User = apps.get_model("auth", "User")
    UserProfile = apps.get_model("uploader", "UserProfile")
    for user in User.objects.all():
        full_name = f"{getattr(user, 'first_name', '')} {getattr(user, 'last_name', '')}".strip()
        UserProfile.objects.get_or_create(
            user=user,
            defaults={
                "display_name": full_name or user.username,
                "storage_quota_mb": 5120,
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ("uploader", "0006_alter_uploadedfile_file_alter_uploadedfile_title_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="UserProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("display_name", models.CharField(blank=True, max_length=150)),
                ("storage_quota_mb", models.PositiveIntegerField(default=5120)),
                ("bio", models.TextField(blank=True)),
                ("user", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="profile", to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name="FileActivity",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(choices=[("upload", "Upload"), ("download", "Download"), ("edit", "Edit"), ("delete", "Delete"), ("summarize", "Summarize"), ("search", "Search"), ("chat", "Chat"), ("compress", "Compress")], max_length=20)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="file_activities", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="binary_preview",
            field=models.TextField(blank=True, default=""),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="compressed_size",
            field=models.BigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="compression_mode",
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="compression_ratio",
            field=models.FloatField(default=1.0),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="compression_target_bytes",
            field=models.BigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="content_hash",
            field=models.CharField(blank=True, db_index=True, max_length=64),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="embedding",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="extracted_text_encrypted",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="file_extension",
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="file_size",
            field=models.BigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="is_sensitive",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="last_accessed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="mime_type",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="original_name",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="relative_path",
            field=models.CharField(blank=True, max_length=500),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="sensitive_matches",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="summary",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="tags",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="updated_at",
            field=models.DateTimeField(auto_now=True, null=True),
        ),
        migrations.AddField(
            model_name="uploadedfile",
            name="version",
            field=models.PositiveIntegerField(default=1),
        ),
        migrations.CreateModel(
            name="FileVersion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("version_number", models.PositiveIntegerField()),
                ("title", models.CharField(max_length=150)),
                ("file", models.FileField(upload_to="versions/")),
                ("file_size", models.BigIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("notes", models.CharField(blank=True, max_length=255)),
                ("uploaded_file", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="versions", to="uploader.uploadedfile")),
            ],
            options={
                "ordering": ["-version_number"],
                "unique_together": {("uploaded_file", "version_number")},
            },
        ),
        migrations.AddField(
            model_name="fileactivity",
            name="uploaded_file",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="activities", to="uploader.uploadedfile"),
        ),
        migrations.RunPython(create_profiles, migrations.RunPython.noop),
    ]
