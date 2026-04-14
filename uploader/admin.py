from django.contrib import admin

from .models import ChatMessage, ChatRoom, FileActivity, FileVersion, UploadedFile, UserProfile


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "display_name", "role", "storage_quota_mb", "is_suspended", "must_reset_password")
    list_filter = ("role", "is_suspended", "must_reset_password")
    search_fields = ("user__username", "user__email", "display_name", "admin_notes")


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


@admin.register(ChatRoom)
class ChatRoomAdmin(admin.ModelAdmin):
    list_display = ("user", "assigned_admin", "status", "last_message_at", "updated_at")
    list_filter = ("status",)
    search_fields = ("user__username", "user__email", "assigned_admin__username", "topic")


@admin.register(ChatMessage)
class ChatMessageAdmin(admin.ModelAdmin):
    list_display = ("room", "sender", "is_system", "created_at")
    list_filter = ("is_system", "created_at")
    search_fields = ("sender__username", "message", "room__user__username")
