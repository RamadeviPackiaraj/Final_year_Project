# Generated manually for role-based admin controls and realtime support chat.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def seed_roles_and_rooms(apps, schema_editor):
    User = apps.get_model("auth", "User")
    UserProfile = apps.get_model("uploader", "UserProfile")
    ChatRoom = apps.get_model("uploader", "ChatRoom")

    for user in User.objects.all():
        profile, _ = UserProfile.objects.get_or_create(
            user=user,
            defaults={"display_name": user.username},
        )
        if user.is_staff or user.is_superuser:
            profile.role = "admin"
        elif not profile.role:
            profile.role = "member"
        profile.save()
        ChatRoom.objects.get_or_create(
            user=user,
            defaults={"topic": f"Support for {user.username}"},
        )


class Migration(migrations.Migration):

    dependencies = [
        ("uploader", "0007_ai_upgrade"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="userprofile",
            name="admin_notes",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="userprofile",
            name="is_suspended",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="userprofile",
            name="last_seen_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="userprofile",
            name="must_reset_password",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="userprofile",
            name="role",
            field=models.CharField(choices=[("member", "Member"), ("admin", "Admin")], default="member", max_length=20),
        ),
        migrations.CreateModel(
            name="ChatRoom",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("status", models.CharField(choices=[("open", "Open"), ("archived", "Archived")], default="open", max_length=20)),
                ("topic", models.CharField(blank=True, default="Support channel", max_length=150)),
                ("last_message_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("assigned_admin", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="assigned_chat_rooms", to=settings.AUTH_USER_MODEL)),
                ("user", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="chat_room", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-last_message_at", "-updated_at"]},
        ),
        migrations.CreateModel(
            name="ChatMessage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("message", models.TextField()),
                ("is_system", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("room", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="messages", to="uploader.chatroom")),
                ("sender", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="chat_messages", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["created_at"]},
        ),
        migrations.RunPython(seed_roles_and_rooms, migrations.RunPython.noop),
    ]
