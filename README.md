# PurePlay — AI Video Filtering for Child-Safe Media

PurePlay lets a guardian upload a video (MP4, WebM, AVI or MKV; up to 1 GB and 60 minutes) and get back a filtered copy. Nudity and kissing are blurred and toxic English speech is bleeped by default; a "skip scenes" mode cuts those moments out instead. Subtitles are censored to match, and every job produces a PDF report. The guardian reviews the result, jumping between flagged moments on a timeline, and approves it for a child profile's gallery.

## Repository layout

```
.
├── frontend/                 React 19 + Vite + Tailwind web app (Firebase auth + Firestore)
│   ├── src/                  pages, components, context, lib, firebase config
│   ├── public/               static assets and demo videos
│   ├── tests/                node:test unit tests
│   └── deploy*.bat / .ps1    Firebase Hosting and Vercel deploy helpers
│
├── backend/                  Video processing service, deployed on Modal
│   ├── modal_app.py          Modal app definition: "api" + "process_video" worker
│   ├── cloud_api.py          FastAPI upload / job-status / playback API
│   ├── filtered_pipeline.py  NudeNet + VideoMAE (kissing) + Whisper detection
│   ├── cut_media.py          FFmpeg cut planning and rendering
│   ├── speech_policy.py      English profanity vocabulary
│   ├── test_*.py             backend unit tests
│   ├── modal_*_check.py      cloud smoke test / auth config check
│   └── legacy/               Old local FastAPI server (blur + bleep), engines,
│                             training scripts, datasets and checkpoints
│
├── docs/
│   ├── setup/                LOCAL_MODAL_SETUP, CLOUD_DEPLOYMENT, FILTERING_GUIDE
│   ├── design/               PRD, SDS, model audit
│   ├── testing/              Software testing documentation
│   ├── presentation/         Project slides
│   └── reference/            Reference material
│
└── scripts/                  Repo helper scripts (push_to_github.bat)
```

```
Browser (localhost:5173 or Vercel)
   │  Firebase login (email/password or Google)
   ▼
frontend ──upload video──► Modal "api" ──queue──► Modal "process_video" worker
   ▲                                                 │ NudeNet + VideoMAE + Whisper
   └────── poll job status / play filtered MP4 ◄─────┘ FFmpeg cut + re-scan
```

All commands below are run in **PowerShell** from the repository root (`D:\fyp\FYP-1 PROJECT`) unless noted otherwise.

---

## 1. Prerequisites

| Tool | Version | Needed for |
| --- | --- | --- |
| Node.js | **20.19+ or 22.12+** (needed by `rolldown-vite`) | Frontend |
| Python | 3.11 recommended | Modal CLI (and the optional legacy backend) |
| Firebase project | Free Spark plan is enough | Login + Firestore |
| Modal account | Free monthly credits are enough for a demo | Video processing |

---

## 2. Run the frontend

```powershell
Set-Location "D:\fyp\FYP-1 PROJECT\frontend"
npm install
npm run dev -- --host localhost
```

Open **http://localhost:5173**. The dev server always uses port 5173 (`strictPort`). If the port is taken, see [Troubleshooting](#8-troubleshooting).

You need Firebase values in `frontend/.env` to log in (section 3). You also need a Modal URL in `frontend/.env.local` to process videos (section 4).

---

## 3. Configure Firebase (`frontend/.env`)

1. Create or open a project at https://console.firebase.google.com/.
2. Go to **Project settings → General → Your apps → Web app** and copy the config values.
3. Go to **Authentication → Sign-in method** and enable **Email/Password** (and **Google** if you want it).
4. Go to **Authentication → Settings → Authorized domains** and make sure `localhost` is in the list.
5. Create a **Firestore Database**. It stores profiles (`users/{uid}`), video records, the activity log and weekly digests.
6. Deploy the security rules and indexes (the browser can only read its own records; every status, approval, PIN and
   setting change goes through the API):

   ```powershell
   cd frontend
   npx firebase-tools deploy --only firestore --project <your_project_id>
   ```
7. Copy `frontend/.env.example` to `frontend/.env` and fill it in:

```dotenv
VITE_FIREBASE_API_KEY=...
VITE_FIREBASE_AUTH_DOMAIN=your_project.firebaseapp.com
VITE_FIREBASE_PROJECT_ID=your_project_id
VITE_FIREBASE_STORAGE_BUCKET=your_project.appspot.com
VITE_FIREBASE_MESSAGING_SENDER_ID=...
VITE_FIREBASE_APP_ID=...
VITE_FIREBASE_MEASUREMENT_ID=G-XXXXXXXXXX
```

Every new account is a Guardian. Administrators are marked with a Firebase custom claim, not an email list in the
JavaScript bundle. Grant the first one with the service-account key (section 4.2):

```powershell
.\.venv-modal\Scripts\python.exe scripts/set_admin.py --key path\to\service-account.json --email you@example.com
```

After that, administrators can promote others from **Admin → Users**. The user must sign out and in again to pick up the claim.

Restart `npm run dev` whenever you change a `.env` file.

---

## 4. Video processing on Modal

This section sets up real video filtering. [docs/setup/LOCAL_MODAL_SETUP.md](docs/setup/LOCAL_MODAL_SETUP.md) has a more detailed walkthrough.

### 4.1 Install the Modal CLI (one time, at repo root)

```powershell
python -m venv .venv-modal
.\.venv-modal\Scripts\python.exe -m pip install "modal==1.6.2"
.\.venv-modal\Scripts\python.exe -m modal setup      # opens the browser to log in
```

You do **not** need PyTorch, model downloads, Docker or FFmpeg on your PC.

### 4.2 Create the Modal secret

In the Modal dashboard, open **Secrets → Create new secret → Custom**. Name it exactly `pureplay-config` and create it in the `main` environment:

| Key | Value |
| --- | --- |
| `FIREBASE_PROJECT_ID` | Your Firebase **Project ID** |
| `ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` (add your Vercel URL later) |
| `FIREBASE_SERVICE_ACCOUNT_JSON` | The whole JSON of a key from Firebase **Project settings → Service accounts → Generate new private key** |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Optional. Without them the Monday digest is stored in Firestore and shown on the dashboard, but not emailed |

There is no upload allow-list any more (`ALLOWED_USER_UIDS` is ignored). Any signed-in account with a verified email
(or Google sign-in) can upload, within per-account quotas: 3 GB stored, 10 jobs per day and one job at a time. The
service as a whole keeps at most 20 GB; unfinished uploads are deleted after 24 hours.

Set a budget under **Settings → Usage & Billing** so you stay within the free credits.

### 4.3 Deploy

```powershell
.\.venv-modal\Scripts\python.exe -m modal deploy --env main backend/modal_app.py
```

Copy the **api** URL it prints. It looks like `https://<workspace>--pureplay-ai-api.modal.run`. To check it, open `<api-url>/api/health`. It should return `"status":"online"`.

### 4.4 Point the frontend at Modal (`frontend/.env.local`)

```dotenv
VITE_AI_API_URL=https://<workspace>--pureplay-ai-api.modal.run
VITE_AI_API_MODE=jobs
```

Do not add `/api` or a trailing slash. Restart `npm run dev` after saving.

### 4.5 Use it

1. Sign in and verify your email address.
2. Pick the profile whose policy should apply and open **Upload**. Choose **Blur and bleep** (default) or **Skip scenes**.
   The file is sent in 8 MB parts with SHA-256 checks; if the connection drops, choose the same file again to resume.
3. The video is split into 2-minute chunks (2 s overlap) analysed by up to 4 parallel workers. You can close the page;
   the dashboard updates when the job finishes (2-hour limit per job).
4. Review the filtered video. Click a timeline marker to jump to a filtered moment, toggle the censored subtitles,
   and download the PDF report. Then choose **I reviewed it — add to child gallery**.
5. Switch to the child profile (guardian passcode required to switch back) to see the approved video in the gallery.

If a job fails, check the logs at **Modal → Apps → pureplay-ai → process_video**. For how filtering works and its limits, see [docs/setup/FILTERING_GUIDE.md](docs/setup/FILTERING_GUIDE.md).

---

## 5. Optional: local GPU backend (no Modal)

`backend/local_app.py` runs the same pipeline (same models, `jobflow.run_job`) on your own machine. It needs FFmpeg
on the PATH and the worker packages from `backend/modal_app.py` (torch, transformers, nudenet, openai-whisper,
detoxify, reportlab). It has no accounts or quotas, so use it only on your own computer.

```powershell
python -m uvicorn backend.local_app:app --host 127.0.0.1 --port 8000
```

For the frontend, remove `frontend/.env.local` (or leave `VITE_AI_API_URL` / `VITE_AI_API_MODE` unset). In dev mode the
frontend then calls `http://127.0.0.1:8000` directly.

`backend/legacy/` holds discarded experiments. They are not part of PurePlay; see the banner in its README.

---

## 6. Tests and build

Frontend (in `frontend/`):

```powershell
npm test               # node:test suites (session, authentication, playback rules)
npm run lint
npm run build          # -> frontend/dist
```

Backend (from the repo root):

```powershell
.\.venv-modal\Scripts\python.exe -m pip install fastapi httpx reportlab   # test dependencies; FFmpeg must be on PATH
.\.venv-modal\Scripts\python.exe -m unittest backend.test_media_flow backend.test_cloud_api backend.test_cut_media backend.test_requirements
.\.venv-modal\Scripts\python.exe -m backend.e2e_performance --workdir D:/pureplay-e2e   # 45-minute end-to-end/performance run
.\.venv-modal\Scripts\python.exe -X utf8 -m modal run --env main backend/modal_filter_check.py   # cloud smoke test, uses Modal credits
```

The verification of every report requirement and test case is in
[docs/testing/FINAL_VERIFICATION.md](docs/testing/FINAL_VERIFICATION.md). The production release checklist is in
[docs/setup/RELEASE.md](docs/setup/RELEASE.md).

---

## 7. Deploying the frontend (Vercel)

| Vercel setting | Value |
| --- | --- |
| Root Directory | `frontend` |
| Framework | Vite |
| Build Command | `npm run build` |
| Output Directory | `dist` |
| Env vars | All `VITE_FIREBASE_*`, `VITE_AI_API_URL`, `VITE_AI_API_MODE=jobs` |

After that:

1. Add the Vercel domain to `ALLOWED_ORIGINS` in the Modal secret and redeploy Modal.
2. Add the Vercel domain to Firebase **Authorized domains**.

For a CLI deploy instead, run `frontend\deploy_vercel.bat`. Full details are in [docs/setup/CLOUD_DEPLOYMENT.md](docs/setup/CLOUD_DEPLOYMENT.md).

---

## 8. Troubleshooting

| Problem | Fix |
| --- | --- |
| `Port 5173 is already in use` | A dev server is already running, so just open http://localhost:5173. To restart it: `Get-NetTCPConnection -LocalPort 5173 -State Listen \| % { Stop-Process -Id $_.OwningProcess -Force }` |
| "Firebase is not configured" / login disabled | Fill in `frontend/.env` and restart Vite |
| "Set VITE_AI_API_URL…" on upload | Create `frontend/.env.local` (section 4.4) and restart Vite |
| CORS / network error | The origin must exactly match `ALLOWED_ORIGINS`. Redeploy Modal after editing the secret |
| 401 from API | Sign in again; the Firebase token expired or the project ID in the secret is wrong |
| 403 on upload | Verify your email address, or the account is suspended |
| 409 from API | You already have a job running. Wait for it to finish |
| 413 / 429 from API | File over 1 GB, account quota reached, or too many wrong PINs (wait 5 minutes) |
| Admin pages missing | Run `scripts/set_admin.py`, then sign out and back in |
| `Secret not found` on deploy | The secret must be named exactly `pureplay-config` and be in the `main` environment |

Processed videos stay in the Modal volume `pureplay-media` until you delete them under **Modal → Volumes → pureplay-media → jobs**.
