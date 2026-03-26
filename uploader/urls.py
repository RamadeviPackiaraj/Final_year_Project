from django.shortcuts import redirect
from django.urls import path

from . import views


urlpatterns = [
    path("", lambda request: redirect("login")),
    path("login/", views.user_login, name="login"),
    path("register/", views.user_register, name="register"),
    path("logout/", views.user_logout, name="logout"),
    path("dashboard/", views.dashboard_view, name="dashboard"),
    path("upload/", views.upload_file_view, name="upload"),
    path("files/", views.uploaded_files_view, name="uploaded_files"),
    path("files/<int:file_id>/download/", views.download_file, name="download_file"),
    path("files/download-zip/", views.download_zip, name="download_zip"),
    path("files/<int:file_id>/binary/", views.file_binary_view, name="file_binary"),
    path("edit/<int:file_id>/", views.edit_file, name="edit_file"),
    path("delete/<int:file_id>/", views.delete_file, name="delete_file"),
    path("analytics/", views.analytics, name="analytics"),
    path("profile/", views.profile, name="profile"),
    path("help-support/", views.help_support, name="help_support"),
    path("api/summarize/", views.summarize_api, name="summarize_api"),
    path("api/summarize/<int:file_id>/", views.summarize_api, name="summarize_file_api"),
    path("api/search/", views.search_api, name="search_api"),
    path("api/chat/", views.chat_api, name="chat_api"),
    path("api/detect-sensitive/", views.sensitive_api, name="sensitive_api"),
    path("api/compress/", views.compress_api, name="compress_api"),
]
