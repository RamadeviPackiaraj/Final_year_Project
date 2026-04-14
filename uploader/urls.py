from django.shortcuts import redirect
from django.urls import path

from . import views


urlpatterns = [
    path("", lambda request: redirect("login")),
    path("login/", views.user_login, name="login"),
    path("register/", views.user_register, name="register"),
    path("logout/", views.user_logout, name="logout"),
    path("dashboard/", views.dashboard_view, name="dashboard"),
    path("admin-portal/", views.admin_dashboard_view, name="admin_dashboard"),
    path("admin-portal/users/", views.admin_user_management_view, name="admin_user_management"),
    path("chat/", views.chat_workspace_view, name="chat_workspace"),
    path("api/chat/rooms/<int:room_id>/messages/", views.chat_messages_api, name="chat_messages_api"),
    path("api/chat/rooms/<int:room_id>/send/", views.chat_send_api, name="chat_send_api"),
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
    path("api/ask-image/", views.ask_image_api, name="ask_image_api"),
    path("api/detect-sensitive/", views.sensitive_api, name="sensitive_api"),
    path("api/compress/", views.compress_api, name="compress_api"),
]
