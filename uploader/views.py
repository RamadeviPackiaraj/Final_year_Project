import io
import json
import zipfile
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .forms import (
    CustomUserCreationForm,
    ProfileForm,
    StyledPasswordChangeForm,
    UploadFileForm,
)
from .models import UploadedFile
from .services import (
    answer_question_from_text,
    build_file_payload,
    compress_content,
    create_file_version,
    decrypt_text,
    detect_duplicates,
    get_recent_activity,
    get_recommendations,
    get_storage_stats,
    log_activity,
    reprocess_file_content,
    prepare_download_bytes,
    read_decrypted_file,
    semantic_search,
    target_size_to_bytes,
)


ALLOWED_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".txt", ".csv", ".png", ".jpg", ".jpeg", ".gif",
    ".mp4", ".mov", ".zip", ".json", ".md", ".xlsx", ".xls", ".xlsm", ".ppt", ".pptx", ".rtf",
}


def _is_allowed_file(upload):
    if "." not in upload.name:
        return False
    extension = upload.name.lower()[upload.name.rfind(".") :]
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


def user_login(request):
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            return redirect("dashboard")
        messages.error(request, "Invalid username or password.")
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
    files = UploadedFile.objects.filter(user=request.user)[:6]
    context = {
        "files": files,
        "storage": get_storage_stats(request.user),
        "activity": get_recent_activity(request.user, limit=6),
        "recommendations": get_recommendations(request.user, limit=4),
    }
    return render(request, "uploader/dashboard.html", context)


@login_required
def upload_file_view(request):
    form = UploadFileForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        upload = request.FILES.get("file")
        if not upload:
            messages.error(request, "Please choose a file.")
            return redirect("upload")
        if not _is_allowed_file(upload):
            messages.error(request, "This file type is not allowed for security reasons.")
            return redirect("upload")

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
        return redirect("uploaded_files")
    return render(request, "uploader/upload_file.html", {"form": form})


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
    context = {
        "page_obj": page_obj,
        "query": query,
        "file_type": file_type,
        "date_filter": date_filter,
        "sort": sort,
        "mode": mode,
        "recommendations": get_recommendations(request.user, limit=3),
    }
    return render(request, "uploader/uploaded_files.html", context)


@login_required
def edit_file(request, file_id):
    file_obj = get_object_or_404(UploadedFile, id=file_id, user=request.user)
    form = UploadFileForm(request.POST or None, request.FILES or None, instance=file_obj)
    if request.method == "POST" and form.is_valid():
        upload = request.FILES.get("file")
        if upload:
            if not _is_allowed_file(upload):
                messages.error(request, "This replacement file type is not allowed.")
                return redirect("edit_file", file_id=file_id)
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
        return redirect("uploaded_files")
    return render(request, "uploader/edit_file.html", {"form": form, "file_obj": file_obj})


@login_required
@require_POST
def delete_file(request, file_id):
    file_obj = get_object_or_404(UploadedFile, id=file_id, user=request.user)
    title = file_obj.display_name
    log_activity(request.user, "delete", file_obj, title=title)
    file_obj.file.delete(save=False)
    file_obj.delete()
    messages.success(request, f"{title} deleted.")
    return redirect("uploaded_files")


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
    context = {
        "total_files": files.count(),
        "image_count": files.filter(mime_type__startswith="image/").count(),
        "pdf_count": files.filter(file_extension=".pdf").count(),
        "doc_count": files.filter(file_extension__in=[".doc", ".docx"]).count(),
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
            update_session_auth_hash(request, user)
            messages.success(request, "Password changed successfully.")
            return redirect("profile")

    context = {
        "profile_form": profile_form,
        "password_form": password_form,
        "storage": get_storage_stats(request.user),
        "recent_activity": get_recent_activity(request.user, limit=10),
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
    question = payload.get("question", "")
    text = decrypt_text(file_obj.extracted_text_encrypted)
    answer = answer_question_from_text(question, text)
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
