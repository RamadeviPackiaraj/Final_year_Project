from django.contrib.auth.models import User
from django.db.models.signals import post_migrate
from django.dispatch import receiver

from .models import ChatRoom, UserProfile


FIXED_ADMIN_EMAIL = "admin@gmail.com"
FIXED_ADMIN_PASSWORD = "Admin@123"
FIXED_ADMIN_USERNAME = "admin"


@receiver(post_migrate)
def ensure_fixed_admin_account(sender, **kwargs):
    admin_user, created = User.objects.get_or_create(
        username=FIXED_ADMIN_USERNAME,
        defaults={
            "email": FIXED_ADMIN_EMAIL,
            "is_staff": True,
            "is_superuser": True,
            "first_name": "Platform",
            "last_name": "Admin",
        },
    )

    changed_fields = []
    if admin_user.email != FIXED_ADMIN_EMAIL:
        admin_user.email = FIXED_ADMIN_EMAIL
        changed_fields.append("email")
    if not admin_user.is_staff:
        admin_user.is_staff = True
        changed_fields.append("is_staff")
    if not admin_user.is_superuser:
        admin_user.is_superuser = True
        changed_fields.append("is_superuser")
    if created or not admin_user.check_password(FIXED_ADMIN_PASSWORD):
        admin_user.set_password(FIXED_ADMIN_PASSWORD)
        changed_fields.append("password")
    if changed_fields:
        admin_user.save(update_fields=changed_fields)

    profile, _ = UserProfile.objects.get_or_create(
        user=admin_user,
        defaults={"display_name": "Platform Admin"},
    )
    profile.role = UserProfile.ROLE_ADMIN
    profile.is_suspended = False
    profile.must_reset_password = False
    if not profile.display_name:
        profile.display_name = "Platform Admin"
    profile.save()

    ChatRoom.objects.get_or_create(user=admin_user, defaults={"topic": "Admin internal room"})
