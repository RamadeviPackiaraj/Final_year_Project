from django.conf import settings
from django.db import migrations, models
import django.utils.timezone
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('uploader', '0004_alter_uploadedfile_file_alter_uploadedfile_file_type_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveField(
            model_name='uploadedfile',
            name='file_type',
        ),
        migrations.RemoveField(
            model_name='uploadedfile',
            name='name',
        ),
        migrations.RemoveField(
            model_name='uploadedfile',
            name='size',
        ),
        migrations.RemoveField(
            model_name='uploadedfile',
            name='status',
        ),
        migrations.RemoveField(
            model_name='uploadedfile',
            name='upload_date',
        ),
        migrations.AddField(
            model_name='uploadedfile',
            name='title',
            field=models.CharField(max_length=100, default='Untitled'),
        ),
        migrations.AddField(
            model_name='uploadedfile',
            name='uploaded_at',
            field=models.DateTimeField(auto_now_add=True, default=django.utils.timezone.now),
        ),
        migrations.AddField(
            model_name='uploadedfile',
            name='user',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                to=settings.AUTH_USER_MODEL,
                default=1  # You can change this to the ID of an existing user
            ),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name='uploadedfile',
            name='file',
            field=models.FileField(upload_to='uploads/', default='default.txt'),  # Or a valid dummy file
        ),
    ]
