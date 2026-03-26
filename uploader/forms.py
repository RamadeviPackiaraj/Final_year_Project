from django import forms
from django.contrib.auth.forms import PasswordChangeForm, UserCreationForm
from django.contrib.auth.models import User

from .models import UploadedFile, UserProfile


class StyledFormMixin:
    def apply_common_styles(self):
        for field in self.fields.values():
            existing = field.widget.attrs.get("class", "")
            field.widget.attrs["class"] = f"{existing} app-input".strip()


class UploadFileForm(StyledFormMixin, forms.ModelForm):
    target_size = forms.DecimalField(
        required=False,
        min_value=0.1,
        decimal_places=2,
        max_digits=8,
        widget=forms.NumberInput(attrs={"placeholder": "Target size"}),
    )
    target_unit = forms.ChoiceField(
        choices=[("MB", "MB"), ("GB", "GB")],
        required=False,
    )
    compression_mode = forms.ChoiceField(
        choices=[
            ("auto", "Auto Optimize"),
            ("image", "Image Compression"),
            ("video", "Video Compression"),
            ("pdf", "PDF Compression"),
            ("generic", "ZIP Compression"),
        ],
        required=False,
    )
    folder_name = forms.CharField(required=False)

    class Meta:
        model = UploadedFile
        fields = ["title", "file", "relative_path"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "Enter file title"}),
            "file": forms.ClearableFileInput(attrs={"accept": "*/*"}),
            "relative_path": forms.HiddenInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.apply_common_styles()


class CustomUserCreationForm(StyledFormMixin, UserCreationForm):
    email = forms.EmailField(required=True, widget=forms.EmailInput(attrs={"placeholder": "Email"}))
    username = forms.CharField(widget=forms.TextInput(attrs={"placeholder": "Username"}))
    first_name = forms.CharField(required=False, widget=forms.TextInput(attrs={"placeholder": "First name"}))
    last_name = forms.CharField(required=False, widget=forms.TextInput(attrs={"placeholder": "Last name"}))
    password1 = forms.CharField(widget=forms.PasswordInput(attrs={"placeholder": "Password"}))
    password2 = forms.CharField(widget=forms.PasswordInput(attrs={"placeholder": "Confirm password"}))

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "password1", "password2"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.apply_common_styles()

    def clean_email(self):
        email = self.cleaned_data.get("email")
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("This email address is already in use.")
        return email


class ProfileForm(StyledFormMixin, forms.ModelForm):
    first_name = forms.CharField(required=False)
    last_name = forms.CharField(required=False)
    email = forms.EmailField(required=True)

    class Meta:
        model = UserProfile
        fields = ["display_name", "bio", "storage_quota_mb"]
        widgets = {
            "display_name": forms.TextInput(attrs={"placeholder": "Display name"}),
            "bio": forms.Textarea(attrs={"rows": 4, "placeholder": "Short bio"}),
            "storage_quota_mb": forms.NumberInput(attrs={"min": 256, "step": 256}),
        }

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop("user")
        super().__init__(*args, **kwargs)
        self.fields["first_name"].initial = self.user.first_name
        self.fields["last_name"].initial = self.user.last_name
        self.fields["email"].initial = self.user.email
        self.apply_common_styles()

    def save(self, commit=True):
        profile = super().save(commit=False)
        self.user.first_name = self.cleaned_data["first_name"]
        self.user.last_name = self.cleaned_data["last_name"]
        self.user.email = self.cleaned_data["email"]
        if commit:
            self.user.save()
            profile.save()
        return profile


class StyledPasswordChangeForm(StyledFormMixin, PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.apply_common_styles()
