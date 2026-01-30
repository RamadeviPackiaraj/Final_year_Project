from django.urls import path
from . import views
from django.shortcuts import redirect


urlpatterns = [
    path('', lambda request: redirect('login')),  # or 'dashboard'

    path('login/', views.user_login, name='login'),
    path('register/', views.user_register, name='register'),
    path('logout/', views.user_logout, name='logout'),

    path('upload/', views.upload_file_view, name='upload'),
    path('dashboard/', views.dashboard_view, name='dashboard'),  # Better separation of concerns
    path('files/', views.uploaded_files_view, name='uploaded_files'),
    
    path('edit/<int:file_id>/', views.edit_file, name='edit_file'),
    path('delete/<int:file_id>/', views.delete_file, name='delete_file'),
    
        path('analytics/', views.analytics, name='analytics'),
        path('profile/', views.profile, name='profile'),
      path('help_support/', views.help_support, name='help_support'),

]
