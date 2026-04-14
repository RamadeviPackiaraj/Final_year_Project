from functools import wraps

from django.contrib import messages
from django.shortcuts import redirect


def admin_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        profile = getattr(request.user, "profile", None)
        is_admin = bool(
            request.user.is_authenticated and (
                request.user.is_staff
                or request.user.is_superuser
                or (profile and profile.is_admin)
            )
        )
        if not is_admin:
            messages.error(request, "Admin access is required for that page.")
            return redirect("dashboard")
        return view_func(request, *args, **kwargs)

    return _wrapped
