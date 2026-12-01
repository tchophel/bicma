from django.db import migrations

# The audit log stays append-only. The one exception is the "uploads.view" note (someone opened the Uploads page): it is routine,
# repeats on every page load and has no case attached, so it may be deleted once it is a day old. Everything else, and every
# UPDATE, is still refused by the database itself.
SQL = """
CREATE OR REPLACE FUNCTION forbid_change() RETURNS trigger AS $$
BEGIN
  IF TG_OP = 'DELETE' AND TG_TABLE_NAME = 'core_auditlog' AND OLD.action = 'uploads.view' AND OLD.created_at < now() - interval '1 day' THEN
    RETURN OLD;
  END IF;
  RAISE EXCEPTION '% on % is not permitted: records are append-only', TG_OP, TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;
"""
REVERSE = """
CREATE OR REPLACE FUNCTION forbid_change() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION '% on % is not permitted: records are append-only', TG_OP, TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0026_ndi_dates")]
    operations = [migrations.RunSQL(SQL, REVERSE)]
