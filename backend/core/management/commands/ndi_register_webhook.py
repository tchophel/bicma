from django.core.management.base import BaseCommand, CommandError

from core import ndi


class Command(BaseCommand):
    help = "Register this portal's webhook (NDI_WEBHOOK_URL / NDI_WEBHOOK_TOKEN) with the Bhutan NDI webhook service."

    def handle(self, *args, **opts):
        if not ndi.webhook_enabled():
            raise CommandError("Set NDI_WEBHOOK_URL and NDI_WEBHOOK_TOKEN first.")
        try:
            self.stdout.write(str(ndi.register_webhook()))
        except ndi.NDIError as exc:
            raise CommandError(str(exc))
