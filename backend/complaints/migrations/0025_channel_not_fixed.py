from django.db import migrations, models


class Migration(migrations.Migration):
    """The channel is now chosen from Master data > Channels, so the field no longer carries a fixed list of choices."""
    dependencies = [("complaints", "0024_gewogs"), ("core", "0028_receiving_channels")]
    operations = [migrations.AlterField(model_name="complaint", name="channel", field=models.CharField(default="portal", max_length=20))]
