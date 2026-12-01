import uuid

from django.db import migrations, models

CHANNELS = [("portal", "Public portal", True), ("email", "Email", False), ("phone", "Telephone", False), ("social_media", "Social media", False),
            ("letter", "Physical letter", False), ("walk_in", "Walk-in", False), ("other", "Other", False)]


def seed(apps, schema_editor):
    Channel = apps.get_model("core", "ReceivingChannel")
    for code, name, system in CHANNELS:
        Channel.objects.get_or_create(code=code, defaults={"name": name, "is_system": system})


class Migration(migrations.Migration):
    dependencies = [("core", "0027_expire_view_logs")]
    operations = [
        migrations.CreateModel(
            name="ReceivingChannel",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("code", models.SlugField(help_text="Stored on each complaint; made from the name, never changed", max_length=20, unique=True)),
                ("name", models.CharField(max_length=60, unique=True)),
                ("is_active", models.BooleanField(default=True)),
                ("is_system", models.BooleanField(default=False)),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
