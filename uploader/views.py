import base64
import io
import json
import zipfile
import mimetypes
from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from .decorators import admin_required
from .forms import (
    CustomUserCreationForm,
    ProfileForm,
    StyledPasswordChangeForm,
    UploadFileForm,
)
from .models import ChatMessage, ChatRoom, FileActivity, UploadedFile, UserProfile
from .services import (
    answer_question_from_text,
    answer_question_with_ai,
    ask_ai_from_image,
    build_file_payload,
    compress_content,
    create_file_version,
    decrypt_text,
    detect_duplicates,
    generate_ai_search_brief,
    get_recent_activity,
    get_recommendations,
    get_storage_stats,
    log_activity,
    prepare_download_bytes,
    reprocess_file_content,
    semantic_search,
    target_size_to_bytes,
)
from .signals import FIXED_ADMIN_EMAIL, FIXED_ADMIN_USERNAME


ALLOWED_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".txt", ".csv", ".png", ".jpg", ".jpeg", ".gif",
    ".mp4", ".mov", ".zip", ".json", ".md", ".xlsx", ".xls", ".xlsm", ".ppt", ".pptx", ".rtf",
}


def _is_allowed_file(upload):
    if "." not in upload.name:
        return False
    extension = upload.name.lower()[upload.name.rfind("."):]
    return extension in ALLOWED_EXTENSIONS


def _serialize_file(file_obj):
    duplicate_candidates = detect_duplicates(file_obj.user, file_obj)
    return {
        "id": file_obj.id,
        "title": file_obj.display_name,
        "summary": file_obj.summary,
        "tags": file_obj.tags,
        "size": file_obj.file_size,
        "compressed_size": file_obj.compressed_size,
        "uploaded_at": file_obj.uploaded_at.strftime("%Y-%m-%d %H:%M"),
        "type": file_obj.file_extension.replace(".", "").upper(),
        "sensitive": file_obj.is_sensitive,
        "duplicates": duplicate_candidates,
    }


def _get_return_url(request, fallback="uploaded_files"):
    candidate = request.POST.get("next") or request.GET.get("next")
    if candidate and url_has_allowed_host_and_scheme(candidate, allowed_hosts={request.get_host()}):
        return candidate
    return fallback


def _user_is_admin(user):
    profile = getattr(user, "profile", None)
    return bool(
        user.is_authenticated and (
            user.is_staff or
            user.is_superuser or
            (profile and profile.is_admin)
        )
    )


def _home_route_for(user):
    return "admin_dashboard" if _user_is_admin(user) else "dashboard"


def _get_support_room(user):
    room, _ = ChatRoom.objects.get_or_create(
        user=user,
        defaults={"topic": f"Support for {user.username}"},
    )
    return room


def _is_fixed_admin(user):
    return user.username == FIXED_ADMIN_USERNAME or user.email.lower() == FIXED_ADMIN_EMAIL.lower()


def _serialize_chat_message(message, current_user):
    sender = message.sender
    sender_profile = getattr(sender, "profile", None)
    is_admin_sender = bool(
        sender.is_staff or
        sender.is_superuser or
        (sender_profile and sender_profile.is_admin)
    )
    return {
        "id": message.id,
        "message": message.message,
        "sender": sender.get_full_name() or sender.username,
        "sender_username": sender.username,
        "sender_role": "Admin" if is_admin_sender else "Member",
        "is_admin": is_admin_sender,
        "is_own": sender.id == current_user.id,
        "created_at": timezone.localtime(message.created_at).strftime("%b %d, %H:%M"),
    }


def _get_accessible_room_or_404(request, room_id):
    room = get_object_or_404(ChatRoom.objects.select_related("user", "assigned_admin"), id=room_id)
    if _user_is_admin(request.user) or room.user_id == request.user.id:
        return room
    raise Http404("Chat room not found.")


def user_login(request):
    if request.method == "POST":
        identifier = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user = authenticate(request, username=identifier, password=password)
        if user is not None:
            profile = getattr(user, "profile", None)
            if profile and profile.is_suspended:
                messages.error(request, "This account is suspended. Please contact an administrator.")
            else:
                login(request, user)
                if profile:
                    profile.last_seen_at = timezone.now()
                    profile.save(update_fields=["last_seen_at"])
                    if profile.must_reset_password:
                        messages.info(request, "Your password must be updated before continuing.")
                        return redirect("profile")
                return redirect(_home_route_for(user))
        else:
            messages.error(request, "Invalid email/username or password.")
    return render(request, "uploader/login.html")


def user_register(request):
    form = CustomUserCreationForm(request.POST or None)
    if request.method == "POST":
        username = request.POST.get("username")
        if User.objects.filter(username=username).exists():
            messages.error(request, "Username already exists. Please choose another one.")
        elif form.is_valid():
            user = form.save()
            user.first_name = form.cleaned_data.get("first_name", "")
            user.last_name = form.cleaned_data.get("last_name", "")
            user.email = form.cleaned_data.get("email", "")
            user.save()
            messages.success(request, "Account created successfully. Please log in.")
            return redirect("login")
        else:
            messages.error(request, "Please correct the errors below.")
    return render(request, "uploader/register.html", {"form": form})


@login_required
@require_POST
def user_logout(request):
    logout(request)
    return redirect("login")


@login_required
def dashboard_view(request):
    if _user_is_admin(request.user):
        return redirect("admin_dashboard")

    now = timezone.now()
    files_qs = UploadedFile.objects.filter(user=request.user)
    files = files_qs[:6]
    storage = get_storage_stats(request.user)
    activity = get_recent_activity(request.user, limit=5)
    recent_uploads = files_qs.filter(uploaded_at__gte=now - timedelta(days=7)).count()
    storage_quota = getattr(request.user.profile, "storage_quota_bytes", 0)
    usage_percent = (storage["used_bytes"] / storage_quota * 100) if storage_quota else 0

    context = {
        "files": files,
        "storage": storage,
        "activity": activity,
        "recommendations": get_recommendations(request.user, limit=4),
        "summary_cards": [
            {"title": "Total Files", "value": files_qs.count(), "meta": "Across your secure workspace", "icon": "files"},
            {"title": "Recent Uploads", "value": recent_uploads, "meta": "Added in the last 7 days", "icon": "upload-cloud"},
            {"title": "Storage Used", "value": storage["used_bytes"], "meta": "Protected and indexed", "icon": "database", "filesize": True},
            {"title": "Compression Saved", "value": storage["saved_bytes"], "meta": "Recovered by optimization", "icon": "sparkles", "filesize": True},
        ],
        "storage_usage_percent": round(min(usage_percent, 100), 1),
        "sensitive_files_count": files_qs.filter(is_sensitive=True).count(),
    }
    return render(request, "uploader/dashboard.html", context)


@login_required
@admin_required
def admin_dashboard_view(request):
    if request.method == "POST":
        announcement = request.POST.get("announcement", "").strip()
        if announcement:
            target_users = User.objects.select_related("profile").exclude(id=request.user.id)
            for target in target_users:
                room = _get_support_room(target)
                ChatMessage.objects.create(
                    room=room,
                    sender=request.user,
                    message=announcement,
                    is_system=True,
                )
                room.assigned_admin = room.assigned_admin or request.user
                room.status = ChatRoom.STATUS_OPEN
                room.last_message_at = timezone.now()
                room.save(update_fields=["assigned_admin", "status", "last_message_at", "updated_at"])
            messages.success(request, "Broadcast announcement sent to every support room.")
            return redirect("admin_dashboard")

    member_qs = User.objects.select_related("profile").filter(profile__role=UserProfile.ROLE_MEMBER)
    risky_users = member_qs.annotate(
        file_count=Count("uploaded_files", distinct=True),
        sensitive_count=Count("uploaded_files", filter=Q(uploaded_files__is_sensitive=True), distinct=True),
        room_messages=Count("chat_room__messages", distinct=True),
        storage_used=Sum("uploaded_files__compressed_size"),
    ).order_by("-sensitive_count", "-storage_used", "-file_count")[:6]

    total_storage = UploadedFile.objects.aggregate(total=Sum("compressed_size"))["total"] or 0
    recent_activity = FileActivity.objects.select_related("user", "uploaded_file")[:8]
    chat_rooms = ChatRoom.objects.select_related("user", "assigned_admin").filter(user__profile__role=UserProfile.ROLE_MEMBER)[:6]

    context = {
        "summary_cards": [
            {"title": "Members", "value": member_qs.count(), "icon": "users", "meta": "Registered workspace members"},
            {"title": "Admins", "value": User.objects.filter(profile__role=UserProfile.ROLE_ADMIN).count(), "icon": "shield-check", "meta": "Users with elevated controls"},
            {"title": "Protected Files", "value": UploadedFile.objects.count(), "icon": "files", "meta": "Files across every workspace"},
            {"title": "Storage Indexed", "value": total_storage, "icon": "database", "meta": "Encrypted data managed platform-wide", "filesize": True},
        ],
        "flagged_files_count": UploadedFile.objects.filter(is_sensitive=True).count(),
        "suspended_users_count": User.objects.filter(profile__is_suspended=True).count(),
        "password_reset_count": User.objects.filter(profile__must_reset_password=True).count(),
        "open_rooms_count": ChatRoom.objects.filter(status=ChatRoom.STATUS_OPEN, user__profile__role=UserProfile.ROLE_MEMBER).count(),
        "recent_activity": recent_activity,
        "risky_users": risky_users,
        "chat_rooms": chat_rooms,
    }
    return render(request, "uploader/admin_dashboard.html", context)


@login_required
@admin_required
def admin_user_management_view(request):
    if request.method == "POST":
        target_user = get_object_or_404(User, id=request.POST.get("user_id"))
        action = request.POST.get("action", "").strip()
        profile = target_user.profile

        if _is_fixed_admin(target_user) and action in {"toggle_suspend", "toggle_role"}:
            messages.error(request, "The fixed platform admin account cannot be demoted or suspended.")
            return redirect("admin_user_management")

        if action == "toggle_suspend":
            profile.is_suspended = not profile.is_suspended
            profile.save(update_fields=["is_suspended"])
            state = "suspended" if profile.is_suspended else "reactivated"
            messages.success(request, f"{target_user.username} has been {state}.")
        elif action == "toggle_role":
            if profile.role == UserProfile.ROLE_ADMIN:
                profile.role = UserProfile.ROLE_MEMBER
                target_user.is_staff = False
                target_user.save(update_fields=["is_staff"])
            else:
                profile.role = UserProfile.ROLE_ADMIN
                target_user.is_staff = True
                target_user.save(update_fields=["is_staff"])
            profile.save(update_fields=["role"])
            messages.success(request, f"{target_user.username} now has the {profile.get_role_display().lower()} role.")
        elif action == "toggle_reset":
            profile.must_reset_password = not profile.must_reset_password
            profile.save(update_fields=["must_reset_password"])
            messages.success(request, f"Password reset policy updated for {target_user.username}.")
        elif action == "grant_bonus":
            profile.storage_quota_mb += 1024
            profile.save(update_fields=["storage_quota_mb"])
            messages.success(request, f"{target_user.username} received an extra 1 GB of storage.")
        elif action == "save_profile":
            quota = request.POST.get("storage_quota_mb", "").strip()
            notes = request.POST.get("admin_notes", "").strip()
            if quota.isdigit():
                profile.storage_quota_mb = max(int(quota), 256)
            profile.admin_notes = notes
            profile.save(update_fields=["storage_quota_mb", "admin_notes"])
            messages.success(request, f"Admin settings updated for {target_user.username}.")
        return redirect("admin_user_management")

    query = request.GET.get("q", "").strip()
    users = User.objects.select_related("profile").annotate(
        file_count=Count("uploaded_files", distinct=True),
        flagged_count=Count("uploaded_files", filter=Q(uploaded_files__is_sensitive=True), distinct=True),
        chat_count=Count("chat_room__messages", distinct=True),
        storage_used=Sum("uploaded_files__compressed_size"),
    ).order_by("username")

    if query:
        users = users.filter(
            Q(username__icontains=query) |
            Q(email__icontains=query) |
            Q(first_name__icontains=query) |
            Q(last_name__icontains=query) |
            Q(profile__display_name__icontains=query)
        )

    context = {
        "users": users,
        "query": query,
        "fixed_admin_email": FIXED_ADMIN_EMAIL,
        "fixed_admin_password": "Admin@123",
    }
    return render(request, "uploader/admin_users.html", context)


@login_required
def chat_workspace_view(request):
    if _user_is_admin(request.user):
        rooms = list(
            ChatRoom.objects.select_related("user", "assigned_admin").filter(
                user__profile__role=UserProfile.ROLE_MEMBER
            )
        )
        selected_room = None
        requested_room = request.GET.get("room")
        if requested_room:
            selected_room = _get_accessible_room_or_404(request, requested_room)
        elif rooms:
            selected_room = rooms[0]
    else:
        selected_room = _get_support_room(request.user)
        rooms = [selected_room]

    chat_messages = []
    if selected_room:
        chat_messages = list(selected_room.messages.select_related("sender"))

    context = {
        "chat_rooms": rooms,
        "selected_room": selected_room,
        "chat_messages": chat_messages,
        "is_admin_workspace": _user_is_admin(request.user),
    }
    return render(request, "uploader/chat_workspace.html", context)


@login_required
@require_GET
def chat_messages_api(request, room_id):
    room = _get_accessible_room_or_404(request, room_id)
    chat_messages = room.messages.select_related("sender")
    return JsonResponse({"messages": [_serialize_chat_message(item, request.user) for item in chat_messages]})


@login_required
@require_POST
def chat_send_api(request, room_id):
    room = _get_accessible_room_or_404(request, room_id)
    payload = json.loads(request.body or "{}")
    message_text = (payload.get("message") or "").strip()
    if not message_text:
        return JsonResponse({"error": "Message is required."}, status=400)

    chat_message = ChatMessage.objects.create(
        room=room,
        sender=request.user,
        message=message_text,
    )
    room.last_message_at = chat_message.created_at
    room.status = ChatRoom.STATUS_OPEN
    if _user_is_admin(request.user) and room.assigned_admin_id is None:
        room.assigned_admin = request.user
    room.save(update_fields=["last_message_at", "status", "assigned_admin", "updated_at"])

    profile = getattr(request.user, "profile", None)
    if profile:
        profile.last_seen_at = timezone.now()
        profile.save(update_fields=["last_seen_at"])

    FileActivity.objects.create(
        user=request.user,
        action="chat",
        metadata={"room_id": room.id, "preview": message_text[:80]},
    )
    return JsonResponse({"message": _serialize_chat_message(chat_message, request.user)})


@login_required
def upload_file_view(request):
    form = UploadFileForm(request.POST or None, request.FILES or None)
    return_url = _get_return_url(request)
    if request.method == "POST" and form.is_valid():
        upload = request.FILES.get("file")
        if not upload:
            messages.error(request, "Please choose a file.")
            return redirect(f"{redirect('upload').url}?{urlencode({'next': return_url})}")
        if not _is_allowed_file(upload):
            messages.error(request, "This file type is not allowed for security reasons.")
            return redirect(f"{redirect('upload').url}?{urlencode({'next': return_url})}")

        payload = build_file_payload(
            upload,
            target_size=form.cleaned_data.get("target_size"),
            target_unit=form.cleaned_data.get("target_unit") or "MB",
            compression_mode=form.cleaned_data.get("compression_mode") or "auto",
        )
        uploaded_file = form.save(commit=False)
        uploaded_file.user = request.user
        uploaded_file.original_name = payload["original_name"]
        uploaded_file.mime_type = payload["mime_type"]
        uploaded_file.file_extension = payload["file_extension"]
        uploaded_file.file_size = payload["file_size"]
        uploaded_file.compressed_size = payload["compressed_size"]
        uploaded_file.compression_ratio = payload["compression_ratio"]
        uploaded_file.compression_target_bytes = payload["compression_target_bytes"]
        uploaded_file.compression_mode = payload["compression_mode"]
        uploaded_file.tags = payload["tags"]
        uploaded_file.summary = payload["summary"]
        uploaded_file.extracted_text_encrypted = payload["extracted_text_encrypted"]
        uploaded_file.sensitive_matches = payload["sensitive_matches"]
        uploaded_file.is_sensitive = payload["is_sensitive"]
        uploaded_file.content_hash = payload["content_hash"]
        uploaded_file.embedding = payload["embedding"]
        uploaded_file.binary_preview = payload["binary_preview"]
        if not uploaded_file.title:
            uploaded_file.title = payload["original_name"]
        uploaded_file.file.save(payload["original_name"], payload["content_file"], save=False)
        uploaded_file.save()
        log_activity(
            request.user,
            "upload",
            uploaded_file,
            compression=payload["compression_meta"],
            saved_bytes=payload["saved_bytes"],
            duplicates=detect_duplicates(request.user, uploaded_file),
        )
        messages.success(request, "File uploaded securely and indexed for AI search.")
        return redirect(return_url)
    return render(request, "uploader/upload_file.html", {"form": form, "return_url": return_url})


@login_required
def uploaded_files_view(request):
    files_qs = UploadedFile.objects.filter(user=request.user)
    query = request.GET.get("q", "").strip()
    file_type = request.GET.get("type", "").strip().lower()
    date_filter = request.GET.get("date", "").strip()
    sort = request.GET.get("sort", "-uploaded_at").strip()
    mode = request.GET.get("mode", "normal").strip()

    if file_type:
        files_qs = files_qs.filter(file_extension__icontains=file_type)

    if date_filter == "7d":
        files_qs = files_qs.filter(uploaded_at__gte=timezone.now() - timedelta(days=7))
    elif date_filter == "30d":
        files_qs = files_qs.filter(uploaded_at__gte=timezone.now() - timedelta(days=30))

    if query:
        if mode == "ai":
            file_ids = [file_obj.id for file_obj in semantic_search(query, files_qs)]
            ordered = {file_id: index for index, file_id in enumerate(file_ids)}
            files = list(files_qs.filter(id__in=file_ids))
            files.sort(key=lambda item: ordered.get(item.id, 9999))
        else:
            files = files_qs.filter(
                Q(title__icontains=query) |
                Q(original_name__icontains=query) |
                Q(summary__icontains=query)
            )
        log_activity(request.user, "search", None, query=query, mode=mode)
    else:
        files = files_qs

    if sort == "name":
        files = files.order_by("title") if hasattr(files, "order_by") else sorted(files, key=lambda item: item.display_name.lower())
    elif sort == "size":
        files = files.order_by("-compressed_size") if hasattr(files, "order_by") else sorted(files, key=lambda item: item.compressed_size, reverse=True)
    else:
        files = files.order_by("-uploaded_at") if hasattr(files, "order_by") else sorted(files, key=lambda item: item.uploaded_at, reverse=True)

    paginator = Paginator(files, 8)
    page_obj = paginator.get_page(request.GET.get("page"))
    ai_search_brief = ""
    if query and mode == "ai":
        ai_search_brief = generate_ai_search_brief(query, list(page_obj.object_list))
    context = {
        "page_obj": page_obj,
        "query": query,
        "file_type": file_type,
        "date_filter": date_filter,
        "sort": sort,
        "mode": mode,
        "ai_search_brief": ai_search_brief,
        "recommendations": get_recommendations(request.user, limit=3),
    }
    return render(request, "uploader/uploaded_files.html", context)


@login_required
def edit_file(request, file_id):
    file_obj = get_object_or_404(UploadedFile, id=file_id, user=request.user)
    form = UploadFileForm(request.POST or None, request.FILES or None, instance=file_obj)
    return_url = _get_return_url(request)
    if request.method == "POST" and form.is_valid():
        upload = request.FILES.get("file")
        if upload:
            if not _is_allowed_file(upload):
                messages.error(request, "This replacement file type is not allowed.")
                return redirect(f"{redirect('edit_file', file_id=file_id).url}?{urlencode({'next': return_url})}")
            create_file_version(file_obj, notes="Auto-saved before edit")
            payload = build_file_payload(
                upload,
                target_size=form.cleaned_data.get("target_size"),
                target_unit=form.cleaned_data.get("target_unit") or "MB",
                compression_mode=form.cleaned_data.get("compression_mode") or "auto",
            )
            file_obj.original_name = payload["original_name"]
            file_obj.mime_type = payload["mime_type"]
            file_obj.file_extension = payload["file_extension"]
            file_obj.file_size = payload["file_size"]
            file_obj.compressed_size = payload["compressed_size"]
            file_obj.compression_ratio = payload["compression_ratio"]
            file_obj.compression_target_bytes = payload["compression_target_bytes"]
            file_obj.compression_mode = payload["compression_mode"]
            file_obj.tags = payload["tags"]
            file_obj.summary = payload["summary"]
            file_obj.extracted_text_encrypted = payload["extracted_text_encrypted"]
            file_obj.sensitive_matches = payload["sensitive_matches"]
            file_obj.is_sensitive = payload["is_sensitive"]
            file_obj.content_hash = payload["content_hash"]
            file_obj.embedding = payload["embedding"]
            file_obj.binary_preview = payload["binary_preview"]
            file_obj.version += 1
            file_obj.file.save(payload["original_name"], payload["content_file"], save=False)

        updated = form.save(commit=False)
        file_obj.title = updated.title
        file_obj.relative_path = updated.relative_path
        file_obj.save()
        log_activity(request.user, "edit", file_obj, version=file_obj.version)
        messages.success(request, "File details updated.")
        return redirect(return_url)
    return render(request, "uploader/edit_file.html", {"form": form, "file_obj": file_obj, "return_url": return_url})


@login_required
@require_POST
def delete_file(request, file_id):
    file_obj = get_object_or_404(UploadedFile, id=file_id, user=request.user)
    return_url = _get_return_url(request)
    title = file_obj.display_name
    log_activity(request.user, "delete", file_obj, title=title)
    file_obj.file.delete(save=False)
    file_obj.delete()
    messages.success(request, f"{title} deleted.")
    return redirect(return_url)


@login_required
def download_file(request, file_id):
    file_obj = get_object_or_404(UploadedFile, id=file_id, user=request.user)
    decrypted = prepare_download_bytes(file_obj)
    file_obj.last_accessed_at = timezone.now()
    file_obj.save(update_fields=["last_accessed_at"])
    log_activity(request.user, "download", file_obj)
    response = HttpResponse(decrypted, content_type=file_obj.mime_type or "application/octet-stream")
    response["Content-Disposition"] = f'attachment; filename="{file_obj.original_name or file_obj.display_name}"'
    return response


@login_required
@require_POST
def download_zip(request):
    ids = request.POST.getlist("file_ids")
    files = UploadedFile.objects.filter(user=request.user, id__in=ids)
    archive_stream = io.BytesIO()
    with zipfile.ZipFile(archive_stream, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for file_obj in files:
            archive.writestr(file_obj.original_name or file_obj.display_name, prepare_download_bytes(file_obj))
    archive_stream.seek(0)
    log_activity(request.user, "download", None, bulk_ids=ids, archive=True)
    return FileResponse(archive_stream, as_attachment=True, filename="secure_bundle.zip")


@login_required
def analytics(request):
    files = UploadedFile.objects.filter(user=request.user)
    image_count = files.filter(mime_type__startswith="image/").count()
    pdf_count = files.filter(file_extension=".pdf").count()
    doc_count = files.filter(file_extension__in=[".doc", ".docx"]).count()
    other_count = max(files.count() - image_count - pdf_count - doc_count, 0)
    recent_uploads = files.filter(uploaded_at__gte=timezone.now() - timedelta(days=7)).count()
    sensitive_count = files.filter(is_sensitive=True).count()
    context = {
        "total_files": files.count(),
        "image_count": image_count,
        "pdf_count": pdf_count,
        "doc_count": doc_count,
        "other_count": other_count,
        "recent_uploads": recent_uploads,
        "sensitive_count": sensitive_count,
        "storage": get_storage_stats(request.user),
    }
    return render(request, "uploader/analytics.html", context)


@login_required
def profile(request):
    profile_form = ProfileForm(request.POST or None, instance=request.user.profile, user=request.user)
    password_form = StyledPasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "profile" and profile_form.is_valid():
            profile_form.save()
            messages.success(request, "Profile updated successfully.")
            return redirect("profile")
        if action == "password" and password_form.is_valid():
            user = password_form.save()
            request.user.profile.must_reset_password = False
            request.user.profile.save(update_fields=["must_reset_password"])
            update_session_auth_hash(request, user)
            messages.success(request, "Password changed successfully.")
            return redirect("profile")

    context = {
        "profile_form": profile_form,
        "password_form": password_form,
        "storage": get_storage_stats(request.user),
        "recent_activity": get_recent_activity(request.user, limit=6),
    }
    return render(request, "uploader/profile.html", context)


@login_required
def help_support(request):
    if request.method == "POST":
        messages.success(request, "Your message has been sent. Our team will contact you soon.")
        return redirect("help_support")
    return render(request, "uploader/help_support.html")


@login_required
@require_POST
def summarize_api(request, file_id=None):
    if file_id:
        file_obj = get_object_or_404(UploadedFile, id=file_id, user=request.user)
    else:
        payload = json.loads(request.body or "{}")
        file_obj = get_object_or_404(UploadedFile, id=payload.get("file_id"), user=request.user)
    file_obj = reprocess_file_content(file_obj)
    log_activity(request.user, "summarize", file_obj)
    return JsonResponse(
        {
            "summary": file_obj.summary,
            "tags": file_obj.tags,
            "has_text": bool(decrypt_text(file_obj.extracted_text_encrypted).strip()),
        }
    )


@login_required
@require_GET
def search_api(request):
    query = request.GET.get("q", "").strip()
    files = UploadedFile.objects.filter(user=request.user)
    results = semantic_search(query, files) if query else list(files[:10])
    log_activity(request.user, "search", None, query=query, mode="api-ai")
    return JsonResponse({"results": [_serialize_file(file_obj) for file_obj in results[:10]]})


@login_required
@require_POST
def chat_api(request):
    payload = json.loads(request.body or "{}")
    file_obj = get_object_or_404(UploadedFile, id=payload.get("file_id"), user=request.user)
    file_obj = reprocess_file_content(file_obj)
    question = payload.get("question", "")
    text = decrypt_text(file_obj.extracted_text_encrypted)
    answer = answer_question_with_ai(file_obj.display_name, question, text)
    log_activity(request.user, "chat", file_obj, question=question)
    return JsonResponse({"answer": answer, "summary": file_obj.summary})


@login_required
@require_GET
def sensitive_api(request):
    file_obj = get_object_or_404(UploadedFile, id=request.GET.get("file_id"), user=request.user)
    return JsonResponse(
        {
            "sensitive": file_obj.is_sensitive,
            "matches": file_obj.sensitive_matches,
        }
    )


@login_required
@require_POST
def compress_api(request):
    upload = request.FILES.get("file")
    if not upload:
        return JsonResponse({"error": "File is required."}, status=400)
    target_size = request.POST.get("target_size")
    target_unit = request.POST.get("target_unit", "MB")
    mode = request.POST.get("compression_mode", "auto")
    raw_bytes = upload.read()
    mime_type = upload.content_type or "application/octet-stream"
    target_bytes = target_size_to_bytes(target_size, target_unit)
    compressed_bytes, metadata = compress_content(raw_bytes, upload.name, mime_type, target_bytes, mode)
    log_activity(
        request.user,
        "compress",
        None,
        filename=upload.name,
        mode=metadata.get("mode"),
        before=len(raw_bytes),
        after=len(compressed_bytes),
    )
    return JsonResponse(
        {
            "filename": upload.name,
            "before_size": len(raw_bytes),
            "after_size": len(compressed_bytes),
            "saved_bytes": max(len(raw_bytes) - len(compressed_bytes), 0),
            "ratio": round(len(compressed_bytes) / max(len(raw_bytes), 1), 3),
            "mode": metadata.get("mode"),
            "details": metadata,
        }
    )


@login_required
@require_GET
def file_binary_view(request, file_id):
    file_obj = get_object_or_404(UploadedFile, id=file_id, user=request.user)
    return JsonResponse({"binary": file_obj.binary_preview, "filename": file_obj.display_name})


@login_required
@require_POST
def ask_image_api(request):
    upload = request.FILES.get("image")
    if not upload:
        try:
            payload = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            payload = {}
        image_data_url = payload.get("image")
        question = (payload.get("question") or "").strip()
        if not image_data_url:
            return JsonResponse({"error": "Image file is required."}, status=400)
        if "," not in image_data_url:
            return JsonResponse({"error": "Invalid base64 image payload."}, status=400)
        header, encoded = image_data_url.split(",", 1)
        mime_type = "image/png"
        if header.startswith("data:") and ";base64" in header:
            mime_type = header[5:].split(";")[0] or mime_type
        try:
            image_bytes = io.BytesIO(base64.b64decode(encoded)).getvalue()
        except Exception:
            return JsonResponse({"error": "Could not decode base64 image."}, status=400)
        filename = f"uploaded-image{mimetypes.guess_extension(mime_type) or '.png'}"
    else:
        mime_type = upload.content_type or mimetypes.guess_type(upload.name)[0] or "image/png"
        if not mime_type.startswith("image/"):
            return JsonResponse({"error": "Only image files are supported."}, status=400)
        image_bytes = upload.read()
        filename = upload.name
        question = (request.POST.get("question") or "").strip()

    if not question:
        question = "Describe this image and answer the user's request."

    result = ask_ai_from_image(image_bytes, filename, question, mime_type=mime_type)
    log_activity(
        request.user,
        "chat",
        None,
        mode="ask-image",
        filename=filename,
        confidence=result.get("confidence"),
    )
    return JsonResponse(result)
