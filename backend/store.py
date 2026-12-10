"""Trusted data access for the API and the workers.

FirestoreStore uses the Firebase Admin SDK with a service-account key held in a
Modal secret. Admin SDK writes bypass the Firestore Security Rules, so every
write here must already have been authorised by the caller (cloud_api.py).
MemoryStore implements the same interface for tests and local development.
"""

import copy
import json
import threading
import time
import uuid

DEFAULT_SETTINGS = {"nsfwThreshold": 0.72, "profanityThreshold": 0.58}


class MemoryStore:
    def __init__(self):
        self.users, self.videos, self.pins, self.activity = {}, {}, {}, []
        self.settings = dict(DEFAULT_SETTINGS)
        self.disabled, self.digests = {}, {}
        self.claims = {}
        self._lock = threading.Lock()

    # users -----------------------------------------------------------------
    def get_user(self, uid):
        return copy.deepcopy(self.users.get(uid))

    def update_user(self, uid, fields):
        with self._lock:
            self.users.setdefault(uid, {"uid": uid}).update(copy.deepcopy(fields))

    def list_users(self):
        return [copy.deepcopy(u) for u in self.users.values()]

    def set_disabled(self, uid, disabled):
        self.disabled[uid] = bool(disabled)

    def set_admin_claim(self, uid, admin):
        self.claims[uid] = {"admin": bool(admin)}

    # settings --------------------------------------------------------------
    def get_settings(self):
        return {**DEFAULT_SETTINGS, **self.settings}

    def save_settings(self, settings):
        self.settings.update(settings)

    # pins (never readable by clients) ---------------------------------------
    def get_pins(self, uid):
        return copy.deepcopy(self.pins.get(uid, {}))

    def save_pins(self, uid, data):
        self.pins[uid] = copy.deepcopy(data)

    # videos ----------------------------------------------------------------
    def get_video(self, video_id):
        return copy.deepcopy(self.videos.get(video_id))

    def put_video(self, video_id, data):
        self.videos[video_id] = copy.deepcopy(data)

    def update_video(self, video_id, fields):
        if video_id in self.videos:
            self.videos[video_id].update(copy.deepcopy(fields))

    def delete_video(self, video_id):
        self.videos.pop(video_id, None)

    def list_videos(self, uid=None, since=None):
        items = [copy.deepcopy(v) for v in self.videos.values()
                 if uid is None or v.get("user_id") == uid]
        if since is not None:
            items = [v for v in items if v.get("uploaded_at_epoch", 0) >= since]
        return items

    # activity log and digests ----------------------------------------------
    def log(self, uid, action, detail=None):
        self.activity.append({"id": uuid.uuid4().hex, "uid": uid, "action": action,
                              "detail": detail or {}, "at": time.time()})

    def list_activity(self, uid=None, since=None):
        return [a for a in self.activity
                if (uid is None or a["uid"] == uid) and (since is None or a["at"] >= since)]

    def save_digest(self, uid, week, digest):
        self.digests[(uid, week)] = digest


class FirestoreStore:
    """Firebase Admin SDK implementation. Imported lazily on Modal only."""

    def __init__(self, service_account_json, project_id):
        import firebase_admin
        from firebase_admin import auth, credentials, firestore

        info = json.loads(service_account_json)
        name = f"pureplay-{project_id}"
        try:
            app = firebase_admin.get_app(name)
        except ValueError:
            app = firebase_admin.initialize_app(
                credentials.Certificate(info), {"projectId": project_id}, name=name)
        self._auth = auth
        self._app = app
        self.db = firestore.client(app)
        self._server_time = firestore.SERVER_TIMESTAMP

    def _doc(self, collection, key):
        return self.db.collection(collection).document(key)

    def get_user(self, uid):
        snapshot = self._doc("users", uid).get()
        return snapshot.to_dict() if snapshot.exists else None

    def update_user(self, uid, fields):
        self._doc("users", uid).set(fields, merge=True)

    def list_users(self):
        return [d.to_dict() | {"uid": d.id} for d in self.db.collection("users").stream()]

    def set_disabled(self, uid, disabled):
        self._auth.update_user(uid, disabled=bool(disabled), app=self._app)
        if disabled:
            self._auth.revoke_refresh_tokens(uid, app=self._app)

    def set_admin_claim(self, uid, admin):
        self._auth.set_custom_user_claims(uid, {"admin": True} if admin else None, app=self._app)

    def get_settings(self):
        snapshot = self._doc("settings", "moderation").get()
        return {**DEFAULT_SETTINGS, **(snapshot.to_dict() or {})}

    def save_settings(self, settings):
        self._doc("settings", "moderation").set(settings, merge=True)

    def get_pins(self, uid):
        snapshot = self._doc("pins", uid).get()
        return snapshot.to_dict() or {}

    def save_pins(self, uid, data):
        self._doc("pins", uid).set(data)

    def get_video(self, video_id):
        snapshot = self._doc("videos", video_id).get()
        return snapshot.to_dict() if snapshot.exists else None

    def put_video(self, video_id, data):
        self._doc("videos", video_id).set(data)

    def update_video(self, video_id, fields):
        self._doc("videos", video_id).set(fields, merge=True)

    def delete_video(self, video_id):
        self._doc("videos", video_id).delete()

    def list_videos(self, uid=None, since=None):
        query = self.db.collection("videos")
        if uid is not None:
            query = query.where("user_id", "==", uid)
        items = [d.to_dict() for d in query.stream()]
        if since is not None:
            items = [v for v in items if v.get("uploaded_at_epoch", 0) >= since]
        return items

    def log(self, uid, action, detail=None):
        self.db.collection("activity").add({
            "uid": uid, "action": action, "detail": detail or {},
            "at": time.time(), "created_at": self._server_time,
        })

    def list_activity(self, uid=None, since=None):
        query = self.db.collection("activity")
        if uid is not None:
            query = query.where("uid", "==", uid)
        items = [d.to_dict() for d in query.stream()]
        return [a for a in items if since is None or a.get("at", 0) >= since]

    def save_digest(self, uid, week, digest):
        self._doc("digests", f"{uid}_{week}").set(digest)


def store_from_environment():
    import os

    service_account = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
    if not service_account:
        raise RuntimeError("FIREBASE_SERVICE_ACCOUNT_JSON must be set in the pureplay-config secret")
    return FirestoreStore(service_account, os.environ["FIREBASE_PROJECT_ID"].strip())
