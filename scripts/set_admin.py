r"""Grant or revoke the PurePlay administrator role (a Firebase custom claim).

Admin rights are no longer decided by an email list in the browser bundle.
Run once to create the first administrator; later admins can be promoted from
the admin pages. Needs a service-account key file (keep it out of Git):

    .\.venv-modal\Scripts\python.exe scripts\set_admin.py --key path\to\service-account.json --email you@example.com
    .\.venv-modal\Scripts\python.exe scripts\set_admin.py --key key.json --email you@example.com --revoke

The user must sign out and in again (or wait up to an hour) for the claim to apply.
"""
import argparse
import json

import firebase_admin
from firebase_admin import auth, credentials, firestore


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--key", required=True, help="Service-account JSON key file")
    parser.add_argument("--email", required=True, help="Email of an existing PurePlay account")
    parser.add_argument("--revoke", action="store_true", help="Remove the administrator role")
    args = parser.parse_args()

    with open(args.key, encoding="utf-8") as handle:
        info = json.load(handle)
    firebase_admin.initialize_app(credentials.Certificate(info), {"projectId": info["project_id"]})
    user = auth.get_user_by_email(args.email)
    auth.set_custom_user_claims(user.uid, None if args.revoke else {"admin": True})
    firestore.client().collection("users").document(user.uid).set(
        {"role": "guardian" if args.revoke else "admin"}, merge=True)
    print(f"{'Revoked' if args.revoke else 'Granted'} administrator role for {args.email}")


if __name__ == "__main__":
    main()
