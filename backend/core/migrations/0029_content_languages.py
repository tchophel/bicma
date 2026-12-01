import uuid

from django.db import migrations, models

LANGUAGES = ["Dzongkha", "English", "Tshangla (Sharchopkha)", "Lhotshamkha", "Other"]


def seed(apps, schema_editor):
    Language = apps.get_model("core", "ContentLanguage")
    for name in LANGUAGES:
        Language.objects.get_or_create(name=name)


class Migration(migrations.Migration):
    dependencies = [("core", "0028_receiving_channels")]
    operations = [
        migrations.CreateModel(
            name="ContentLanguage",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=80, unique=True)),
                ("is_active", models.BooleanField(default=True)),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
