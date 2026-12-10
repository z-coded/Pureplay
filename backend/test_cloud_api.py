"""API contract tests with fake auth, an in-memory store and no model execution."""

import hashlib
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from backend.cloud_api import PART_BYTES, create_app, firebase_verifier, read_json, write_json
from backend.store import MemoryStore

USERS = {
    "alice": {"uid": "alice", "email_verified": True},
    "bob": {"uid": "bob", "email_verified": True},
    "unverified": {"uid": "unverified", "email_verified": False},
    "admin": {"uid": "admin", "email_verified": True, "admin": True},
}


def household(uid):
    return [{"id": f"guardian_{uid}", "type": "guardian", "policy": {"nudity": 0.8, "profanity": 0.9}},
            {"id": "kid", "type": "child", "policy": {"nudity": 0.3, "profanity": 0.4}}]


class CloudAPITest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.volume = Mock()
        self.submit_job = Mock()
        self.store = MemoryStore()
        for uid in USERS:
            self.store.update_user(uid, {"uid": uid, "profiles": household(uid)})
        self.now = [1_000_000.0]
        self.app = create_app(self.root, self.volume, self.submit_job, self.verify,
                              ["https://pureplay.example"], self.store, clock=lambda: self.now[0])
        self.client = TestClient(self.app)

    def verify(self, token):
        if token not in USERS:
            raise ValueError("bad token")
        return USERS[token]

    @staticmethod
    def auth(uid="alice"):
        return {"Authorization": f"Bearer {uid}"}

    def upload(self, data=b"demo bytes", uid="alice", name="clip.mp4", mode="blur", profile="kid"):
        response = self.client.post("/api/uploads", headers=self.auth(uid), json={
            "filename": name, "size": len(data), "profile_id": profile, "mode": mode})
        if response.status_code != 201:
            return response
        upload_id = response.json()["upload_id"]
        for number in range(0, max(1, -(-len(data) // PART_BYTES))):
            part = data[number * PART_BYTES:(number + 1) * PART_BYTES]
            headers = {**self.auth(uid), "X-Part-SHA256": hashlib.sha256(part).hexdigest()}
            sent = self.client.put(f"/api/uploads/{upload_id}/parts/{number}", content=part, headers=headers)
            self.assertEqual(sent.status_code, 200, sent.text)
        return self.client.post(f"/api/uploads/{upload_id}/complete", headers=self.auth(uid))

    def complete(self, job_id, verified=True):
        directory = self.root / job_id
        for name, body in (("output.mp4", b"0123456789"), ("output.vtt", b"WEBVTT\n"),
                           ("report.pdf", b"%PDF-1.4")):
            (directory / name).write_bytes(body)
        write_json(directory / "result.json",
                   {"success": True, "guardrail_verdict": {"verification_passed": verified}})
        write_json(directory / "status.json", {"status": "complete"})

    # ------------------------------------------------------------ identity
    def test_health_does_not_start_worker(self):
        self.assertEqual(self.client.get("/api/health").json()["mode"], "jobs")
        self.submit_job.assert_not_called()

    def test_forgot_pin_needs_a_fresh_sign_in_and_clears_every_pin(self):
        self.store.save_pins("alice", {"profiles": {"guardian_alice": "x", "kid": "y"},
                                       "failures": 4, "locked_until": self.now[0] + 100})
        reset = lambda: self.client.post("/api/pins/reset", headers=self.auth())  # noqa: E731
        self.assertEqual(reset().status_code, 401)                      # no sign-in time
        USERS["alice"]["auth_time"] = self.now[0] - 3600
        self.addCleanup(USERS["alice"].pop, "auth_time")
        self.assertEqual(reset().status_code, 401)                      # signed in an hour ago
        USERS["alice"]["auth_time"] = self.now[0] - 30
        self.assertEqual(reset().status_code, 200)                      # just re-entered the password
        self.assertEqual(self.store.get_pins("alice"), {"profiles": {}, "failures": 0, "locked_until": 0})
        self.assertEqual(self.store.activity[-1]["action"], "pin_reset")
        self.assertEqual(self.client.get("/api/me", headers=self.auth()).json()["pins"], {})

    def test_account_without_a_record_gets_one_on_first_request(self):
        USERS["newcomer"] = {"uid": "newcomer", "email_verified": True, "email": "new@example.test"}
        self.addCleanup(USERS.pop, "newcomer")
        self.assertIsNone(self.store.get_user("newcomer"))
        self.assertEqual(self.client.get("/api/me", headers=self.auth("newcomer")).status_code, 200)
        record = self.store.get_user("newcomer")
        self.assertEqual((record["uid"], record["role"], record["suspended"], record["email"]),
                         ("newcomer", "guardian", False, "new@example.test"))

    def test_server_errors_reach_the_browser_with_cors_headers(self):
        # e.g. Firestore disabled: the browser must see a 500, not a CORS "network" failure.
        with patch.object(self.store, "get_user", side_effect=RuntimeError("Firestore API disabled")):
            response = self.client.get("/api/me", headers={**self.auth(), "Origin": "https://pureplay.example"})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.headers.get("access-control-allow-origin"), "https://pureplay.example")
        self.assertIn("internal error", response.json()["detail"])

    def test_firebase_project_issuer_and_subject_validation(self):
        verifier = firebase_verifier("pureplay-test")
        claims = {"iss": "https://securetoken.google.com/pureplay-test",
                  "sub": "alice", "auth_time": time.time() - 60}
        with patch("google.oauth2.id_token.verify_firebase_token", return_value=claims) as verify:
            self.assertEqual(verifier("signed-token")["uid"], "alice")
            self.assertEqual(verify.call_args.kwargs["audience"], "pureplay-test")
            for invalid in [{**claims, "iss": "https://other.example"},
                            {**claims, "sub": ""}, {**claims, "auth_time": time.time() + 3600}]:
                verify.return_value = invalid
                with self.assertRaises(ValueError):
                    verifier("signed-token")

    def test_auth_required_and_suspended_accounts_blocked(self):
        self.assertEqual(self.client.get("/api/me").status_code, 401)
        self.assertEqual(self.client.get("/api/me", headers=self.auth("stranger")).status_code, 401)
        self.store.update_user("alice", {"suspended": True})
        self.assertEqual(self.client.get("/api/me", headers=self.auth()).status_code, 403)

    def test_new_verified_accounts_onboard_without_allowlist(self):
        self.assertEqual(self.upload().status_code, 202)
        self.assertEqual(self.upload(uid="unverified").status_code, 403)

    # ------------------------------------------------------------ uploads
    def test_multi_part_upload_is_assembled_committed_and_dispatched(self):
        events = []
        self.volume.commit.side_effect = lambda: events.append("commit")
        self.submit_job.side_effect = lambda _: events.append("spawn")
        data = bytes(range(256)) * (PART_BYTES // 256 * 2 + 10)  # three parts
        response = self.upload(data, name="movie.mkv")
        self.assertEqual(response.status_code, 202, response.text)
        job_id = response.json()["job_id"]
        self.assertEqual(events[-1], "spawn")
        self.assertEqual(events[-2], "commit")
        self.assertEqual((self.root / job_id / "input.mkv").read_bytes(), data)
        self.assertFalse(any((self.root / "_uploads").iterdir()))
        video = self.store.get_video(job_id)
        self.assertEqual((video["status"], video["user_id"], video["mode"]), ("Processing", "alice", "blur"))
        self.assertEqual(self.client.get(f"/api/jobs/{job_id}", headers=self.auth()).json()["status"], "queued")

    def test_policy_is_resolved_on_the_server(self):
        job_id = self.upload(mode="cut").json()["job_id"]
        policy = read_json(self.root / job_id / "job.json")["policy"]
        self.assertEqual((policy["profile_type"], policy["mode"], policy["nudity_threshold"]), ("child", "cut", 0.3))
        self.assertEqual(self.upload(uid="bob", profile="not-mine").status_code, 400)

    def test_admin_threshold_caps_profile_policy(self):
        self.store.save_settings({"nsfwThreshold": 0.4, "profanityThreshold": 0.5})
        job_id = self.upload(profile="guardian_alice").json()["job_id"]
        policy = read_json(self.root / job_id / "job.json")["policy"]
        self.assertEqual((policy["nudity_threshold"], policy["toxicity_threshold"]), (0.4, 0.5))

    def test_upload_validation(self):
        start = lambda **body: self.client.post("/api/uploads", headers=self.auth(), json={
            "filename": "a.mp4", "size": 10, "profile_id": "kid", **body})
        self.assertEqual(start(filename="a.exe").status_code, 400)
        self.assertEqual(start(size=1024 ** 3 + 1).status_code, 413)
        self.assertEqual(start(mode="pixelate").status_code, 400)
        upload_id = start().json()["upload_id"]
        part = b"0123456789"
        bad = self.client.put(f"/api/uploads/{upload_id}/parts/0", content=part,
                              headers={**self.auth(), "X-Part-SHA256": "00"})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.client.post(f"/api/uploads/{upload_id}/complete",
                                          headers=self.auth()).status_code, 409)
        other = self.client.get(f"/api/uploads/{upload_id}", headers=self.auth("bob"))
        self.assertEqual(other.status_code, 404)

    def test_resume_reports_received_parts(self):
        start = self.client.post("/api/uploads", headers=self.auth(), json={
            "filename": "a.mp4", "size": PART_BYTES + 5, "profile_id": "kid"}).json()
        part = b"x" * PART_BYTES
        self.client.put(f"/api/uploads/{start['upload_id']}/parts/0", content=part,
                        headers={**self.auth(), "X-Part-SHA256": hashlib.sha256(part).hexdigest()})
        state = self.client.get(f"/api/uploads/{start['upload_id']}", headers=self.auth()).json()
        self.assertEqual((state["received"], state["part_count"]), ([0], 2))

    def test_incomplete_uploads_expire_after_a_day(self):
        upload_id = self.client.post("/api/uploads", headers=self.auth(), json={
            "filename": "a.mp4", "size": 5, "profile_id": "kid"}).json()["upload_id"]
        self.now[0] += 25 * 60 * 60
        self.upload(uid="bob")
        self.assertFalse((self.root / "_uploads" / upload_id).exists())

    def test_one_active_job_and_daily_quota(self):
        self.assertEqual(self.upload().status_code, 202)
        self.assertEqual(self.upload().status_code, 409)
        for job in self.root.glob("*/job.json"):
            write_json(job.parent / "status.json", {"status": "complete"})
        for _ in range(9):
            self.assertEqual(self.upload().status_code, 202)
            for job in self.root.glob("*/job.json"):
                write_json(job.parent / "status.json", {"status": "complete"})
        self.assertEqual(self.upload().status_code, 429)

    # ------------------------------------------------------------ results
    def test_other_user_cannot_read_or_delete_job(self):
        job_id = self.upload().json()["job_id"]
        headers = self.auth("bob")
        self.assertEqual(self.client.get(f"/api/jobs/{job_id}", headers=headers).status_code, 404)
        self.complete(job_id)
        self.assertEqual(self.client.delete(f"/api/jobs/{job_id}", headers=headers).status_code, 404)
        self.assertEqual(self.client.post(f"/api/videos/{job_id}/approve", headers=headers).status_code, 404)

    def test_files_need_the_token(self):
        job_id = self.upload().json()["job_id"]
        self.assertEqual(self.client.get(f"/api/media/{job_id}").status_code, 404)
        self.complete(job_id)
        result = self.client.get(f"/api/jobs/{job_id}", headers=self.auth()).json()["result"]
        for key, kind in (("media_path", "video/mp4"), ("subtitles_path", "text/vtt"),
                          ("report_path", "application/pdf")):
            self.assertEqual(self.client.get(result[key].split("?")[0]).status_code, 404)
            response = self.client.get(result[key])
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.headers["content-type"].startswith(kind))
        self.assertIn("attachment", self.client.get(result["report_path"]).headers["content-disposition"])
        ranged = self.client.get(result["media_path"], headers={"Range": "bytes=2-5"})
        self.assertEqual((ranged.status_code, ranged.content), (206, b"2345"))

    def test_approval_requires_verified_output(self):
        job_id = self.upload().json()["job_id"]
        approve = lambda: self.client.post(f"/api/videos/{job_id}/approve", headers=self.auth())
        self.assertEqual(approve().status_code, 409)
        self.complete(job_id, verified=False)
        self.assertEqual(approve().status_code, 409)
        self.complete(job_id, verified=True)
        self.assertEqual(approve().status_code, 200)
        self.assertEqual(self.store.get_video(job_id)["status"], "Approved")
        self.client.post(f"/api/videos/{job_id}/unapprove", headers=self.auth())
        self.assertEqual(self.store.get_video(job_id)["status"], "Pending")

    def test_flagged_video_cannot_be_approved(self):
        job_id = self.upload().json()["job_id"]
        self.complete(job_id)
        flag = lambda body: self.client.post(f"/api/admin/videos/{job_id}/status", json=body,
                                             headers=self.auth("admin"))
        self.assertEqual(flag({"status": "Flagged"}).status_code, 400)  # a reason is required (FR-2.3)
        self.assertEqual(flag({"status": "Flagged", "reason": "Reported by a parent"}).status_code, 200)
        video = self.store.get_video(job_id)
        self.assertEqual((video["admin_reason"], video["admin_actor"]), ("Reported by a parent", "admin"))
        self.assertEqual(self.store.activity[-1]["detail"]["reason"], "Reported by a parent")
        self.assertEqual(self.client.post(f"/api/videos/{job_id}/approve",
                                          headers=self.auth()).status_code, 409)

    def test_delete_rules(self):
        job_id = self.upload().json()["job_id"]
        self.assertEqual(self.client.delete(f"/api/jobs/{job_id}", headers=self.auth()).status_code, 409)
        self.complete(job_id)
        self.assertEqual(self.client.delete(f"/api/jobs/{job_id}", headers=self.auth()).status_code, 200)
        self.assertFalse((self.root / job_id).exists())
        self.assertIsNone(self.store.get_video(job_id))

    def test_expired_job_reports_failure_and_does_not_block(self):
        job_id = self.upload().json()["job_id"]
        self.now[0] += 3 * 60 * 60
        self.assertEqual(self.client.get(f"/api/jobs/{job_id}", headers=self.auth()).json()["status"], "failed")
        self.assertEqual(self.upload().status_code, 202)

    # ------------------------------------------------------------ PINs
    def test_pins_are_hashed_and_locked_out(self):
        set_pin = lambda **body: self.client.post("/api/pins/set", headers=self.auth(), json=body)
        verify = lambda pin, profile="guardian_alice": self.client.post(
            "/api/pins/verify", headers=self.auth(), json={"profile_id": profile, "pin": pin})
        self.assertEqual(set_pin(profile_id="guardian_alice", pin="12a4").status_code, 400)
        self.assertEqual(set_pin(profile_id="guardian_alice", pin="1234").status_code, 200)
        stored = self.store.get_pins("alice")["profiles"]["guardian_alice"]
        self.assertNotIn("1234", str(stored))
        self.assertEqual(verify("1234").status_code, 200)
        # Changing any PIN now requires the guardian PIN.
        self.assertEqual(set_pin(profile_id="kid", pin="5555").status_code, 403)
        self.assertEqual(set_pin(profile_id="kid", pin="5555", current_guardian_pin="1234").status_code, 200)
        self.assertEqual(self.client.get("/api/me", headers=self.auth()).json()["pins"],
                         {"guardian_alice": True, "kid": True})
        for _ in range(5):
            self.assertEqual(verify("0000").status_code, 403)
        self.assertEqual(verify("1234").status_code, 429)
        self.now[0] += 301
        self.assertEqual(verify("1234").status_code, 200)
        # 5 wrong PINs plus the PIN change attempted without the guardian PIN.
        self.assertEqual(sum(a["action"] == "pin_failed" for a in self.store.activity), 6)

    # ------------------------------------------------------------ admin
    def test_admin_actions_need_admin_claim(self):
        job_id = self.upload().json()["job_id"]
        self.complete(job_id)
        for headers, code in ((self.auth(), 403), (self.auth("admin"), 200)):
            self.assertEqual(self.client.post("/api/admin/users/bob/suspend", json={"suspended": True},
                                              headers=headers).status_code, code)
            self.assertEqual(self.client.put("/api/admin/settings", headers=headers, json={
                "nsfwThreshold": 0.5, "profanityThreshold": 0.6}).status_code, code)
        self.assertTrue(self.store.disabled["bob"])
        self.assertEqual(self.client.get("/api/me", headers=self.auth("bob")).status_code, 403)
        self.assertEqual(self.store.get_settings()["nsfwThreshold"], 0.5)
        self.assertEqual(self.client.put("/api/admin/settings", headers=self.auth("admin"), json={
            "nsfwThreshold": 2, "profanityThreshold": 0.6}).status_code, 422)
        self.assertEqual(self.client.delete(f"/api/admin/videos/{job_id}",
                                            headers=self.auth("admin")).status_code, 200)
        self.assertIn("suspend", [a["action"] for a in self.store.activity])

    def test_admin_approval_needs_verified_output(self):
        job_id = self.upload().json()["job_id"]
        set_status = lambda status: self.client.post(f"/api/admin/videos/{job_id}/status",
                                                     json={"status": status}, headers=self.auth("admin"))
        self.assertEqual(set_status("Approved").status_code, 409)
        self.complete(job_id)
        self.assertEqual(set_status("Approved").status_code, 200)
        self.assertEqual(self.store.get_video(job_id)["status"], "Approved")
        self.assertEqual(set_status("Deleted").status_code, 400)
        self.store.put_video("orphan", {"user_id": "bob"})
        self.assertEqual(self.client.delete("/api/admin/videos/orphan", headers=self.auth("admin")).status_code, 200)


if __name__ == "__main__":
    unittest.main()
