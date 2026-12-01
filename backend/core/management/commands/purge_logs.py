import datetime as dt

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import ApiHealthCheck, AuditLog, ApiLog, EmailLog, SmsLog


class Command(BaseCommand):
    help = "Delete API call, email and SMS log rows older than a week (--api-days, --mail-days), and API health checks older than --days (default 90). The audit log is never touched, except the routine \"uploads.view\" notes, which go after one day."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=90)
        parser.add_argument("--mail-days", type=int, default=7, help="how long the email and SMS lists (Logs > Email, SMS) are kept: one week")
        parser.add_argument("--api-days", type=int, default=7, help="how long the API call list (Logs > API) is kept: one week")

    def handle(self, *args, **opts):
        cutoff = timezone.now() - dt.timedelta(days=opts["days"])
        total = 0
        n, _ = ApiLog.objects.filter(created_at__lt=timezone.now() - dt.timedelta(days=opts["api_days"])).delete()
        total += n
        for model in (EmailLog, SmsLog):
            n, _ = model.objects.filter(created_at__lt=timezone.now() - dt.timedelta(days=opts["mail_days"])).delete()
            total += n
        n, _ = ApiHealthCheck.objects.filter(checked_at__lt=cutoff).delete()
        total += n
        total += AuditLog.purge_expired_views()
        self.stdout.write(f"Deleted {total} old log rows.")
