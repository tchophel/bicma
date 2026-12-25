import base64
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core import captcha, quota


class CaptchaTests(TestCase):
    def test_response_carries_no_answer_text(self):
        with mock.patch("secrets.choice", side_effect=list("QXZJK")):
            body = APIClient().get("/api/public/captcha/").json()
        self.assertEqual(set(body), {"token", "image"})
        png = base64.b64decode(body["image"].split(",", 1)[1])
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertNotIn(b"QXZJK", png)

    def test_single_use_even_on_a_worker_with_an_empty_cache(self):
        c = captcha.new_challenge()
        self.assertTrue(captcha.verify(c.token, c.code))
        cache.clear()  # what another gunicorn worker sees
        self.assertFalse(captcha.verify(c.token, c.code))

    def test_wrong_answer_burns_the_challenge(self):
        c = captcha.new_challenge()
        self.assertFalse(captcha.verify(c.token, "?????"))
        self.assertFalse(captcha.verify(c.token, c.code))


class IdentityQuotaTests(TestCase):
    def test_counter_blocks_after_limit_and_reports_wait(self):
        self.assertEqual([quota.take("k", 2, 60), quota.take("k", 2, 60)], [0, 0])
        self.assertTrue(0 < quota.take("k", 2, 60) <= 60)

    def test_same_contact_is_limited_across_formats(self):
        from complaints.views import _identity_wait
        for _ in range(3):
            self.assertEqual(_identity_wait({"email": "a@example.org"}), 0)
        self.assertGreater(_identity_wait({"email": " A@Example.org "}), 0)
        self.assertEqual(_identity_wait({"email": "b@example.org"}), 0)


class BindingAndAbuseTests(TestCase):
    def test_answer_needs_the_cookie_it_was_issued_with(self):
        c = captcha.new_challenge("browser-a")
        self.assertFalse(captcha.verify(c.token, c.code, "browser-b"))
        c = captcha.new_challenge("browser-a")
        self.assertTrue(captcha.verify(c.token, c.code, "browser-a"))

    def test_captcha_endpoint_sets_the_cookie(self):
        cookie = APIClient().get("/api/public/captcha/").cookies["captcha_bind"]
        self.assertTrue(cookie["httponly"])

    def test_repeated_text_is_refused(self):
        from complaints.views import _duplicate_wait
        data = {"description": "The network has been down in our village for a week."}
        self.assertEqual([_duplicate_wait(data) for _ in range(3)], [0, 0, 0])
        self.assertGreater(_duplicate_wait(data), 0)

    def test_admins_are_alerted_once(self):
        from accounts.models import Role, User
        from complaints.views import _watch_velocity
        from core.models import Notification
        User.objects.create_user(email="admin@example.org", password="x-Long-pass-123", role=Role.SUPER_ADMIN)
        with self.settings(PUBLIC_VELOCITY_ALERT=(2, 3600)):
            for _ in range(5):
                _watch_velocity()
        self.assertEqual(Notification.objects.count(), 1)


@override_settings(SMS_API_URL="http://sms.invalid/send")
class SmsFallbackTests(TestCase):
    """Complainants with no email address are reached by SMS."""

    def complaint(self, **kw):
        from .models import Complaint
        return Complaint.objects.create(reference=kw.pop("reference"), subject="No signal", cid="11111111111", **kw)

    def test_sms_only_without_email(self):
        from . import services
        from core.models import SmsLog, NotificationLog
        with mock.patch("urllib.request.urlopen") as send:
            send.return_value.__enter__.return_value.status = 200
            c = self.complaint(reference="SMS-1", phone="17123456")
            services.send_event(c, "acknowledgement", services.complainant_address(c))
            self.assertEqual(send.call_count, 1)
            self.assertEqual(NotificationLog.objects.get().status, "sent")
            self.assertEqual(SmsLog.objects.get().recipient, "17123456")
            with_email = self.complaint(reference="SMS-2", phone="17123456", email="a@example.com")
            self.assertEqual(services.complainant_address(with_email), "a@example.com")

    def test_tracking_code_by_sms_is_not_logged_and_opens_only_that_phone(self):
        from core.models import SmsLog
        mine = self.complaint(reference="SMS-3", phone="17123456")
        other = self.complaint(reference="SMS-4", phone="17999999")
        api = APIClient()
        with mock.patch("urllib.request.urlopen") as send, mock.patch("secrets.randbelow", return_value=123456):
            send.return_value.__enter__.return_value.status = 200
            api.post("/api/public/track/otp/", {"identifier": mine.reference}, format="json")
        self.assertEqual(SmsLog.objects.get().message, "")
        opened = api.post("/api/public/track/otp/verify/", {"identifier": mine.reference, "code": "123456"}, format="json")
        self.assertEqual([c["reference"] for c in opened.json()["complaints"]], [mine.reference])
        self.assertNotIn(other.reference, str(opened.json()))

    @override_settings(SMS_API_URL="")
    def test_off_without_url(self):
        from . import services
        self.assertEqual(services.complainant_address(self.complaint(reference="SMS-5", phone="17123456")), "")
