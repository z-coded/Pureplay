# PurePlay 1.0.0 production release

## Build the package

From the repository root (Node 20+, Python venv `.venv-modal`, FFmpeg on PATH):

```powershell
.\.venv-modal\Scripts\python.exe scripts\package_release.py
```

This runs lint, the frontend and backend test suites and `npm run build`, then writes
`release/pureplay-1.0.0.zip` and its `.sha256` file. The archive contains the built web app (`frontend/dist`),
Firebase hosting config, Firestore rules and indexes, the backend service modules (no tests or legacy code), the setup
guides and the verification results. The script refuses to package `.env` files or anything that looks like a private
key. The `release/` folder is not committed.

## Deploy, in this order

1. **Modal secret** `pureplay-config` (environment `main`): `FIREBASE_PROJECT_ID`, `ALLOWED_ORIGINS` (your production
   web origin), `FIREBASE_SERVICE_ACCOUNT_JSON`, and the `SMTP_*` keys if completion emails and the Monday digest
   should be emailed. See README §4.2.
2. **Backend:** `.\.venv-modal\Scripts\python.exe -m modal deploy --env main backend/modal_app.py`, then check that
   `<api-url>/api/health` returns `"status":"online"` and `"pipeline":"pureplay-v3"`.
3. **Firestore rules and indexes:** `cd frontend; npx firebase deploy --only firestore:rules,firestore:indexes`.
4. **First administrator:** register the account first, then
   `.\.venv-modal\Scripts\python.exe scripts\set_admin.py --key <service-account.json> --email <admin email>`.
   The user must sign out and in again to receive the claim. Keep the key file out of Git.
5. **Frontend:** set `VITE_FIREBASE_*`, `VITE_AI_API_URL=<api-url>` and `VITE_AI_API_MODE=jobs` in the hosting
   provider (Vercel: Project → Settings → Environment Variables), then deploy `frontend/` (Vercel) or
   `npx firebase deploy --only hosting` after `npm run build`.
6. **Firebase Authentication:** add the production domain under Authentication → Settings → Authorized domains, and
   enable Email/Password and Google sign-in.

## Acceptance checks on the live system

- Register, verify the email, sign in, change the password on **Account**, sign out, and reset the password by email.
- Create a Child and a Teen profile; set a guardian PIN; confirm the child profile cannot open settings and that
  switching back to the guardian needs the PIN (five wrong attempts lock it).
- Upload a short MP4 in each mode; confirm the completion notice, the two-lane timeline with severity labels, the
  censored subtitles and the PDF report. Approve it and play it from the child profile.
- As administrator: withhold a video with a reason, restore it, and check the activity log shows the reason.
- Run `python -X utf8 -m modal run --env main backend/modal_filter_check.py` once to check the real models.

## Rollback

Modal keeps earlier deployments: **Modal → Apps → pureplay-ai → Deployments → Roll back**. Vercel: promote the previous
deployment. Firestore rules: redeploy the previous `firestore.rules` from git.
