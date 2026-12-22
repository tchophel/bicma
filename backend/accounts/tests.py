"""Bhutan NDI sign-in: hosted page, webhook and the deep-link auto-redirect (/ndi/return). NDI itself is never called: core.ndi is mocked."""
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings

from accounts.models import User
from core import ndi, ndi_result
from core.models import NdiVerification

EID = "EMP-1001"
THREAD = "thread-aaaa-1111"
HOSTED = "https://id-stage.bhutanndi.com/v/abc123"
OK = {"type": "present-proof/presentation-result", "verification_result": "ProofValidated",
      "requested_presentation": {"revealed_attrs": {"EID": [{"value": EID}], "Date of Birth": [{"value": "1980-07-21"}],
                                                    "Date of Appointment": [{"value": "2010-01-05"}]}}}
REJECTED = {"type": "present-proof/rejected", "verification_result": "ProofRejected"}


def proof(thread=THREAD):
    return {"thread_id": thread, "hosted_page_url": HOSTED}


@override_settings(NDI={**settings.NDI, "CLIENT_ID": "c", "CLIENT_SECRET": "s", "WEBHOOK_TOKEN": "t",
                        "WEBHOOK_URL": "https://x/api/auth/ndi/webhook/", "REQUIRE_DATES": True, "PROOF_TTL_SECONDS": 300})
class NdiSignInTests(TestCase):
    def setUp(self):
        cache.clear()  # the sign-in endpoints are rate limited
        self.user = User.objects.create_user(email="officer@example.bt", password="x" * 14, employee_id=EID, role="investigator",
                                             date_of_birth="1980-07-21", date_of_appointment="2010-01-05")
        for name, ret in (("create_proof_request", proof()), ("subscribe_webhook", True), ("unsubscribe_webhook", None)):
            p = mock.patch.object(ndi, name, return_value=ret)
            p.start()
            self.addCleanup(p.stop)

    def start(self, thread=THREAD):
        ndi.create_proof_request.return_value = proof(thread)
        r = self.client.post("/api/auth/ndi/start/", {}, content_type="application/json")
        self.assertEqual(r.status_code, 201)
        return r.json()

    def status(self):
        return self.client.get("/api/auth/ndi/status/").json()

    def ret(self, code="code1"):
        return self.client.post("/api/auth/ndi/return/", {"response_code": code}, content_type="application/json")

    def logged_in(self):
        return "_auth_user_id" in self.client.session

    # --- proof request / session binding ---
    def test_start_returns_only_the_hosted_page_and_binds_thread_to_session(self):
        self.assertEqual(self.start(), {"hostedPageUrl": HOSTED})
        self.assertEqual(self.client.session["ndi_thread"], THREAD)
        self.assertTrue(NdiVerification.objects.filter(pk=THREAD, status="pending").exists())

    def test_start_without_remember_me_keeps_the_earlier_choice(self):
        """"Continue with Bhutan NDI" on the return page starts again without knowing what was ticked on the sign-in page."""
        self.client.post("/api/auth/ndi/start/", {"remember_me": True}, content_type="application/json")
        self.start("thread-2")
        self.assertTrue(self.client.session["ndi_remember_me"])

    def create(self, data, status_code=201, redirect="https://app.example/ndi/return"):
        """Run the real create_proof_request against a faked NDI answer; returns the request bodies sent."""
        mock.patch.stopall()
        sent = []

        def fake(method, url, **kw):
            sent.append(dict(kw.get("json")))
            return mock.Mock(status_code=status_code, text="", json=lambda: {"data": data})
        with mock.patch("core.ndi._call", side_effect=fake), mock.patch("core.ndi.authenticate", return_value="tok"), \
                override_settings(NDI={**settings.NDI, "REDIRECT_URI": redirect}):
            try:
                return ndi.create_proof_request(), sent
            except ndi.NDIError as exc:
                return exc, sent

    def test_proof_request_sends_redirect_uri_and_returns_the_hosted_page_as_given(self):
        out, sent = self.create({"proofRequestThreadId": "t1", "hostedPageUrl": HOSTED})
        self.assertEqual(sent[0]["redirectUri"], "https://app.example/ndi/return")
        self.assertEqual(out, {"thread_id": "t1", "hosted_page_url": HOSTED})

    def test_proof_request_without_a_hosted_page_is_an_error(self):
        out, _ = self.create({"proofRequestThreadId": "t1", "deepLinkURL": "https://w/", "proofRequestURL": "p"})
        self.assertIsInstance(out, ndi.NDIError)

    def test_refused_redirect_uri_is_not_retried_without_it(self):
        out, sent = self.create({}, status_code=400)
        self.assertIsInstance(out, ndi.NDIError)
        self.assertEqual(len(sent), 1)

    def test_no_return_address_means_not_configured(self):
        out, sent = self.create({}, redirect="")
        self.assertIsInstance(out, ndi.NotConfigured)
        self.assertEqual(sent, [])

    # --- only NDI's own success result counts ---
    def persisted(self, payload):
        self.start()
        ndi_result.persist(THREAD, payload)
        return NdiVerification.objects.get(pk=THREAD).status

    def test_success_needs_the_presentation_result_type(self):
        self.assertEqual(self.persisted({**OK, "type": "present-proof/something-else"}), "pending")

    def test_success_needs_proof_validated(self):
        """A marker elsewhere in the message does not make an unvalidated proof a success."""
        self.assertEqual(self.persisted({**OK, "verification_result": "ProofUnverified", "note": "ProofValidated", "verified": True}), "pending")

    # --- error return from the hosted page: the hint is ignored, the server checks the thread ---
    def test_error_return_of_a_completed_verification_signs_in(self):
        self.start()
        with mock.patch.object(ndi, "proof_result") as result, mock.patch.object(ndi, "presentation", return_value=(200, OK)):
            self.assertEqual(self.ret("").json()["status"], "stored")
            result.assert_not_called()
        self.assertEqual(self.status()["status"], "verified")

    def test_error_return_of_an_unfinished_verification_does_not_sign_in(self):
        self.start()
        with mock.patch.object(ndi, "presentation", return_value=(409, {})), mock.patch("time.sleep"):
            self.assertEqual(self.ret("").json()["status"], "pending")
        self.assertFalse(self.logged_in())

    # --- mobile return: success ---
    def test_return_success_signs_in_via_presentation(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(200, {"status": "completed", "threadId": THREAD})), \
                mock.patch.object(ndi, "presentation", return_value=(200, OK)):
            self.assertEqual(self.ret().json()["status"], "stored")
        r = self.status()
        self.assertEqual(r["status"], "verified")
        self.assertTrue(self.logged_in())

    def test_completed_alone_is_not_a_sign_in(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(200, {"status": "completed", "threadId": THREAD})), \
                mock.patch.object(ndi, "presentation", return_value=(409, {"data": {"status": "verifying"}})), mock.patch("time.sleep"):
            self.assertEqual(self.ret().json()["status"], "pending")
        self.assertEqual(self.status()["status"], "pending")
        self.assertFalse(self.logged_in())

    def test_presentation_without_validation_is_not_a_sign_in(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(200, {"status": "completed", "threadId": THREAD})), \
                mock.patch.object(ndi, "presentation", return_value=(200, {"type": "present-proof/presentation-result", "verification_result": "ProofUnverified"})):
            self.assertEqual(self.ret().json()["status"], "pending")
        self.assertFalse(self.logged_in())

    # --- rejected / failed / expired ---
    def test_rejected_presentation(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(200, {"status": "completed", "threadId": THREAD})), \
                mock.patch.object(ndi, "presentation", return_value=(200, REJECTED)):
            self.assertEqual(self.ret().json()["status"], "failed")
        self.assertEqual(self.status()["status"], "failed")
        self.assertFalse(self.logged_in())

    def test_failed_proof_result(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(200, {"status": "failed", "threadId": THREAD})):
            self.assertEqual(self.ret().json()["status"], "failed")
        self.assertFalse(self.logged_in())

    def test_pending_proof_result_keeps_waiting(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(200, {"status": "pending"})):
            self.assertEqual(self.ret().json()["status"], "pending")

    def test_expired_request_is_refused(self):
        self.start()
        NdiVerification.objects.filter(pk=THREAD).update(status="verified", cid=EID, birth_date="1980-07-21", appointment_date="2010-01-05")
        with override_settings(NDI={**settings.NDI, "PROOF_TTL_SECONDS": -1}):
            self.assertEqual(self.status()["status"], "expired")
        self.assertFalse(self.logged_in())

    def test_expired_code_410_recovers_from_stored_thread(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(410, {})), mock.patch.object(ndi, "presentation", return_value=(200, OK)):
            self.assertEqual(self.ret().json()["status"], "stored")
        self.assertEqual(self.status()["status"], "verified")

    def test_410_with_nothing_shared_stays_pending_not_signed_in(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(410, {})), mock.patch.object(ndi, "presentation", return_value=(409, {})), mock.patch("time.sleep"):
            self.assertEqual(self.ret().json()["status"], "pending")
        self.assertFalse(self.logged_in())

    def test_503_is_temporary(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(503, {})):
            self.assertEqual(self.ret().json()["status"], "pending")
        with mock.patch.object(ndi, "proof_result", return_value=(410, {})), mock.patch.object(ndi, "presentation", return_value=(503, {})), mock.patch("time.sleep"):
            self.assertEqual(self.ret().json()["status"], "pending")
        self.assertFalse(self.logged_in())

    def test_ndi_unreachable_is_temporary(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", side_effect=ndi.NDIError("down")):
            self.assertEqual(self.ret().json()["status"], "pending")

    def test_blocked_409_fails(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(410, {})), mock.patch.object(ndi, "presentation", return_value=(409, {"data": {"status": "blocked"}})):
            self.assertEqual(self.ret().json()["status"], "failed")

    # --- wrong thread / binding ---
    def test_code_for_another_thread_is_refused(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(200, {"status": "completed", "threadId": "someone-elses-thread"})), \
                mock.patch.object(ndi, "presentation", return_value=(200, OK)) as pres:
            self.assertEqual(self.ret().json()["status"], "mismatch")
            pres.assert_not_called()
        self.assertFalse(self.logged_in())
        self.assertEqual(NdiVerification.objects.get(pk=THREAD).status, "pending")

    def test_return_without_a_started_sign_in_is_refused(self):
        r = self.ret()
        self.assertEqual(r.status_code, 404)
        self.assertFalse(self.logged_in())

    def test_other_browser_cannot_use_the_thread(self):
        self.start()
        NdiVerification.objects.filter(pk=THREAD).update(status="verified", cid=EID, birth_date="1980-07-21", appointment_date="2010-01-05")
        from django.test import Client
        other = Client()
        self.assertEqual(other.get("/api/auth/ndi/status/", {"threadId": THREAD}).status_code, 404)
        with mock.patch.object(ndi, "proof_result", return_value=(410, {})):
            self.assertEqual(other.post("/api/auth/ndi/return/", {"response_code": "c"}, content_type="application/json").status_code, 404)
        self.assertNotIn("_auth_user_id", other.session)

    # --- the wallet returns to a browser that did not start the sign-in (iPhone Safari) ---
    def other_browser_return(self, result=(200, {"status": "completed", "threadId": THREAD}), presentation=(200, OK)):
        from django.test import Client
        other = Client()
        with mock.patch.object(ndi, "proof_result", return_value=result), mock.patch.object(ndi, "presentation", return_value=presentation):
            r = other.post("/api/auth/ndi/return/", {"response_code": "c"}, content_type="application/json")
        self.assertNotIn("_auth_user_id", other.session)
        return other, r

    def test_other_browser_is_told_there_is_no_account(self):
        self.start()
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        other, r = self.other_browser_return()
        self.assertEqual(r.json()["status"], "no_account")
        self.assertIn("No active BICMA account", r.json()["detail"])
        self.assertTrue(r.json()["elsewhere"])
        self.assertEqual(self.status()["status"], "no_account")  # the browser that started it still gets its answer

    def test_other_browser_with_an_account_is_sent_back_and_not_signed_in(self):
        self.start()
        other, r = self.other_browser_return()
        self.assertEqual(r.json()["status"], "elsewhere")
        self.assertEqual(other.get("/api/auth/ndi/status/").status_code, 404)
        self.assertEqual(self.status()["status"], "verified")
        self.assertTrue(self.logged_in())

    def test_other_browser_waits_without_reusing_the_code(self):
        self.start()
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        other, r = self.other_browser_return(presentation=(409, {"data": {"status": "verifying"}}))
        self.assertEqual(r.json()["status"], "pending")
        with mock.patch.object(ndi, "proof_result", return_value=(410, {})), mock.patch.object(ndi, "presentation", return_value=(200, OK)):
            r = other.post("/api/auth/ndi/return/", {"response_code": "c"}, content_type="application/json")
        self.assertEqual(r.json()["status"], "no_account")

    def test_result_is_bound_to_the_session_thread(self):
        self.start("thread-A")
        NdiVerification.objects.create(thread_id="thread-B", status="verified", cid=EID, birth_date="1980-07-21", appointment_date="2010-01-05")
        self.assertEqual(self.client.get("/api/auth/ndi/status/", {"threadId": "thread-B"}).status_code, 404)
        self.assertFalse(self.logged_in())

    # --- replay, duplicates, refresh ---
    def test_duplicate_return_callback_signs_in_once(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(200, {"status": "completed", "threadId": THREAD})), \
                mock.patch.object(ndi, "presentation", return_value=(200, OK)) as pres:
            self.assertEqual(self.ret().json()["status"], "stored")
            self.assertEqual(self.ret().json()["status"], "stored")  # second call: nothing is processed again
            self.assertEqual(pres.call_count, 1)
        self.assertEqual(self.status()["status"], "verified")
        self.assertEqual(NdiVerification.objects.get(pk=THREAD).consumed, True)

    def test_refresh_after_sign_in_cannot_replay(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(200, {"status": "completed", "threadId": THREAD})), mock.patch.object(ndi, "presentation", return_value=(200, OK)):
            self.ret()
        self.assertEqual(self.status()["status"], "verified")
        self.client.post("/api/auth/logout/", content_type="application/json")
        from django.test import Client
        replay = Client()
        self.assertEqual(replay.get("/api/auth/ndi/status/", {"threadId": THREAD}).status_code, 404)
        self.assertEqual(self.client.get("/api/auth/ndi/status/").status_code, 404)  # the session no longer holds the thread

    def test_late_webhook_cannot_change_a_finished_result(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(200, {"status": "completed", "threadId": THREAD})), mock.patch.object(ndi, "presentation", return_value=(200, REJECTED)):
            self.ret()
        ndi_result.persist(THREAD, OK)  # a verified webhook arriving after a rejection must not flip it
        self.assertEqual(NdiVerification.objects.get(pk=THREAD).status, "failed")

    def test_response_code_is_never_stored(self):
        self.start()
        with mock.patch.object(ndi, "proof_result", return_value=(200, {"status": "pending"})):
            self.ret("SECRET-CODE")
        self.assertNotIn("SECRET-CODE", repr(list(NdiVerification.objects.values())))

    # --- interrupted wallet redirect ---
    def test_interrupted_redirect_signs_in_from_the_webhook(self):
        """The user shared in the wallet but never came back to /ndi/return: the webhook result completes the same sign-in."""
        self.start()
        self.assertEqual(self.status()["status"], "pending")
        r = self.client.post("/api/auth/ndi/webhook/", {"thid": THREAD, "type": "present-proof/presentation-result", **OK}, content_type="application/json",
                             HTTP_AUTHORIZATION="Bearer t")
        self.assertEqual(r.status_code, 202)
        self.assertEqual(self.status()["status"], "verified")

    def test_return_page_opened_without_code_uses_stored_thread(self):
        self.start()
        NdiVerification.objects.filter(pk=THREAD).update(status="verified", cid=EID, birth_date="1980-07-21", appointment_date="2010-01-05")
        self.assertEqual(self.status()["status"], "verified")

    # --- webhook result, then the status check ---
    def test_webhook_result_signs_in(self):
        self.start()
        r = self.client.post("/api/auth/ndi/webhook/", {"thid": THREAD, **OK}, content_type="application/json", HTTP_AUTHORIZATION="Bearer t")
        self.assertEqual(r.status_code, 202)
        res = self.status()
        self.assertEqual(res["status"], "verified")
        self.assertEqual(res["user"]["email"], "officer@example.bt")
        self.assertTrue(self.logged_in())

    def test_webhook_rejects_wrong_token(self):
        self.start()
        r = self.client.post("/api/auth/ndi/webhook/", {"thid": THREAD, **OK}, content_type="application/json", HTTP_AUTHORIZATION="Bearer wrong")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(NdiVerification.objects.get(pk=THREAD).status, "pending")

    def test_mobile_and_desktop_share_the_same_login_checks(self):
        """Unknown Employee ID and mismatched dates are refused the same way whichever path delivered the result."""
        self.start()
        NdiVerification.objects.filter(pk=THREAD).update(status="verified", cid="NOBODY", birth_date="1980-07-21", appointment_date="2010-01-05")
        self.assertEqual(self.status()["status"], "no_account")
        self.start("thread-2")
        NdiVerification.objects.filter(pk="thread-2").update(status="verified", cid=EID, birth_date="1999-01-01", appointment_date="2010-01-05")
        self.assertEqual(self.status()["status"], "mismatch")
        self.assertFalse(self.logged_in())
