from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages

from .forms import CustomUserCreationForm, UploadFileForm
from .models import UploadedFile

# -------------------- AUTHENTICATION VIEWS --------------------

def user_login(request):
    if request.method == 'POST':
        username = request.POST['username']
        password = request.POST['password']
        user = authenticate(request, username=username, password=password)

        if user is not None:
            login(request, user)
            return redirect('dashboard')
        else:
            messages.error(request, "Invalid username or password")
    return render(request, 'uploader/login.html')
# views.py
from django.shortcuts import render, redirect
from django.contrib.auth.models import User
from django.contrib import messages
from .forms import CustomUserCreationForm

def user_register(request):
    if request.method == 'POST':
        form = CustomUserCreationForm(request.POST)
        username = request.POST.get('username')

        # Check if username already exists
        if User.objects.filter(username=username).exists():
            messages.error(request, 'Username already exists. Please choose another one.')
        elif form.is_valid():
            form.save()
            messages.success(request, 'Account created successfully! Please log in.')
            return redirect('login')  # Change 'login' to your login URL name
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = CustomUserCreationForm()

    return render(request, 'uploader/register.html', {'form': form})

@login_required
def user_logout(request):
    logout(request)
    return redirect('login')

# -------------------- DASHBOARD --------------------

@login_required
def dashboard_view(request):
    files = UploadedFile.objects.filter(user=request.user)
    return render(request, 'uploader/dashboard.html', {'files': files})

# -------------------- FILE UPLOAD --------------------

@login_required
def upload_file_view(request):
    if request.method == 'POST':
        form = UploadFileForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded_file = form.save(commit=False)
            uploaded_file.user = request.user
            uploaded_file.save()
            return redirect('uploaded_files')
    else:
        form = UploadFileForm()
    return render(request, 'uploader/upload_file.html', {'form': form})

# -------------------- FILE LIST --------------------

@login_required
def uploaded_files_view(request):
    files = UploadedFile.objects.filter(user=request.user)
    return render(request, 'uploader/uploaded_files.html', {'files': files})

# -------------------- EDIT FILE --------------------

@login_required
def edit_file(request, file_id):
    file = get_object_or_404(UploadedFile, id=file_id, user=request.user)
    if request.method == 'POST':
        form = UploadFileForm(request.POST, request.FILES, instance=file)
        if form.is_valid():
            form.save()
            return redirect('uploaded_files')
    else:
        form = UploadFileForm(instance=file)
    return render(request, 'uploader/edit_file.html', {'form': form})

# -------------------- DELETE FILE --------------------

@login_required
def delete_file(request, file_id):
    file = get_object_or_404(UploadedFile, id=file_id, user=request.user)
    file.file.delete()
    file.delete()
    return redirect('uploaded_files')

from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from .models import UploadedFile  # adjust model name if different

@login_required
def analytics(request):
    files = UploadedFile.objects.filter(user=request.user)
    context = {
        'total_files': files.count(),
        'image_count': files.filter(file__icontains='.png').count() + files.filter(file__icontains='.jpg').count() + files.filter(file__icontains='.jpeg').count(),
        'pdf_count': files.filter(file__icontains='.pdf').count(),
        'doc_count': files.filter(file__icontains='.doc').count() + files.filter(file__icontains='.docx').count(),
    }
    return render(request, 'uploader/analytics.html', context)

@login_required
def profile(request):
    user = request.user
    if request.method == 'POST':
        user.email = request.POST.get('email', user.email)
        user.save()
        messages.success(request, "Profile updated successfully!")
        return redirect('uploader/profile')
    return render(request, 'uploader/profile.html', {'user': user})

@login_required
def help_support(request):
    if request.method == 'POST':
        message = request.POST.get('message')
        # You can later save or email this message
        messages.success(request, "Your message has been sent. Our team will contact you soon!")
        return redirect('help_support')
    return render(request, 'uploader/help_support.html')
