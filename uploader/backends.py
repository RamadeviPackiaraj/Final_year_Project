from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q


class EmailOrUsernameModelBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        user_model = get_user_model()
        lookup = username or kwargs.get(user_model.USERNAME_FIELD)
        if lookup is None or password is None:
            return None

        try:
            user = user_model._default_manager.get(
                Q(username__iexact=lookup) | Q(email__iexact=lookup)
            )
        except user_model.DoesNotExist:
            user_model().set_password(password)
            return None
        except user_model.MultipleObjectsReturned:
            user = user_model._default_manager.filter(email__iexact=lookup).order_by("id").first()

        if not user or not user.check_password(password) or not self.user_can_authenticate(user):
            return None
        return user
