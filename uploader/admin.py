from django.contrib import admin

from .models import FileActivity, FileVersion, UploadedFile, UserProfile


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "display_name", "storage_quota_mb")
    search_fields = ("user__username", "user__email", "display_name")


class FileVersionInline(admin.TabularInline):
    model = FileVersion
    extra = 0
    readonly_fields = ("version_number", "created_at", "file_size", "notes")


@admin.register(UploadedFile)
class UploadedFileAdmin(admin.ModelAdmin):
    list_display = (
        "display_name",
        "user",
        "file_extension",
        "file_size",
        "compressed_size",
        "is_sensitive",
        "uploaded_at",
    )
    list_filter = ("file_extension", "is_sensitive", "uploaded_at")
    search_fields = ("title", "original_name", "user__username", "summary")
    inlines = [FileVersionInline]


@admin.register(FileActivity)
class FileActivityAdmin(admin.ModelAdmin):
    list_display = ("user", "action", "uploaded_file", "created_at")
    list_filter = ("action", "created_at")
    search_fields = ("user__username", "uploaded_file__title")
