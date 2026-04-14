import os

from django.contrib.auth.models import User
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver


class UserProfile(models.Model):
    ROLE_MEMBER = "member"
    ROLE_ADMIN = "admin"
    ROLE_CHOICES = [
        (ROLE_MEMBER, "Member"),
        (ROLE_ADMIN, "Admin"),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_MEMBER)
    display_name = models.CharField(max_length=150, blank=True)
    storage_quota_mb = models.PositiveIntegerField(default=5120)
    bio = models.TextField(blank=True)
    is_suspended = models.BooleanField(default=False)
    must_reset_password = models.BooleanField(default=False)
    admin_notes = models.TextField(blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.user.username} profile"

    @property
    def storage_quota_bytes(self):
        return self.storage_quota_mb * 1024 * 1024

    @property
    def is_admin(self):
        return self.role == self.ROLE_ADMIN or self.user.is_staff or self.user.is_superuser


class UploadedFile(models.Model):
    title = models.CharField(max_length=150, blank=True, null=True)
    original_name = models.CharField(max_length=255, blank=True)
    file = models.FileField(upload_to="uploads/", blank=True, null=True)
    relative_path = models.CharField(max_length=500, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="uploaded_files",
        blank=True,
        null=True,
    )
    mime_type = models.CharField(max_length=120, blank=True)
    file_extension = models.CharField(max_length=20, blank=True)
    file_size = models.BigIntegerField(default=0)
    compressed_size = models.BigIntegerField(default=0)
    compression_ratio = models.FloatField(default=1.0)
    compression_target_bytes = models.BigIntegerField(null=True, blank=True)
    compression_mode = models.CharField(max_length=40, blank=True)
    tags = models.JSONField(default=list, blank=True)
    summary = models.TextField(blank=True)
    extracted_text_encrypted = models.TextField(blank=True)
    sensitive_matches = models.JSONField(default=dict, blank=True)
    is_sensitive = models.BooleanField(default=False)
    content_hash = models.CharField(max_length=64, blank=True, db_index=True)
    embedding = models.JSONField(default=list, blank=True)
    binary_preview = models.TextField(blank=True)
    version = models.PositiveIntegerField(default=1)
    last_accessed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return self.title or self.original_name or os.path.basename(self.file.name)

    @property
    def display_name(self):
        return self.title or self.original_name or os.path.basename(self.file.name)

    @property
    def effective_size(self):
        return self.compressed_size or self.file_size or getattr(self.file, "size", 0)


class FileVersion(models.Model):
    uploaded_file = models.ForeignKey(UploadedFile, on_delete=models.CASCADE, related_name="versions")
    version_number = models.PositiveIntegerField()
    title = models.CharField(max_length=150)
    file = models.FileField(upload_to="versions/")
    file_size = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-version_number"]
        unique_together = ("uploaded_file", "version_number")

    def __str__(self):
        return f"{self.uploaded_file.display_name} v{self.version_number}"


class FileActivity(models.Model):
    ACTION_CHOICES = [
        ("upload", "Upload"),
        ("download", "Download"),
        ("edit", "Edit"),
        ("delete", "Delete"),
        ("summarize", "Summarize"),
        ("search", "Search"),
        ("chat", "Chat"),
        ("compress", "Compress"),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="file_activities")
    uploaded_file = models.ForeignKey(
        UploadedFile,
        on_delete=models.CASCADE,
        related_name="activities",
        null=True,
        blank=True,
    )
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.username} {self.action}"


class ChatRoom(models.Model):
    STATUS_OPEN = "open"
    STATUS_ARCHIVED = "archived"
    STATUS_CHOICES = [
        (STATUS_OPEN, "Open"),
        (STATUS_ARCHIVED, "Archived"),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="chat_room")
    assigned_admin = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        related_name="assigned_chat_rooms",
        null=True,
        blank=True,
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OPEN)
    topic = models.CharField(max_length=150, blank=True, default="Support channel")
    last_message_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_message_at", "-updated_at"]

    def __str__(self):
        return f"Chat room for {self.user.username}"


class ChatMessage(models.Model):
    room = models.ForeignKey(ChatRoom, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(User, on_delete=models.CASCADE, related_name="chat_messages")
    message = models.TextField()
    is_system = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.sender.username}: {self.message[:32]}"


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.create(
            user=instance,
            role=UserProfile.ROLE_ADMIN if (instance.is_staff or instance.is_superuser) else UserProfile.ROLE_MEMBER,
            display_name=instance.get_full_name() or instance.username,
        )


@receiver(post_save, sender=User)
def sync_user_profile(sender, instance, **kwargs):
    profile, _ = UserProfile.objects.get_or_create(user=instance)
    if instance.is_staff or instance.is_superuser:
        profile.role = UserProfile.ROLE_ADMIN
    if not profile.display_name:
        profile.display_name = instance.get_full_name() or instance.username
    profile.save()
