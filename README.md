# AI Science Lab

AI Science Lab is a full-stack, AI-guided Physics exploration application. A learner can photograph or describe an everyday object, receive a dynamically generated scientific investigation, and then continue with an open-ended AI tutoring conversation.

## What the application does

1. Accepts a photo from the camera, gallery, or drag-and-drop, plus an optional written observation or question.
2. Sends the image and learning level to a Python FastAPI backend. The backend validates the image, removes embedded EXIF metadata, resizes it, and sends it to the configured vision-capable Google Gemini model.
3. Asks the AI to identify visible features cautiously and generate relevant Physics connections in a structured response. There are no predefined object buttons or hard-coded object explanations.
4. Opens a conversation where the learner can ask follow-up questions, request examples, make predictions, and receive adaptive explanations from the AI.
5. Saves text messages and the generated analysis to PostgreSQL (Neon when deployed), so the current conversation can be restored on the same browser/device. Uploaded image files are not stored in the app database.

## Project structure

```text
ai-science-lab/
├── main.py                  # FastAPI API, image processing, Google Gemini integration, database models
├── requirements.txt         # Python dependencies
├── .env.example             # Safe template; copy to .env for local secrets
├── .gitignore
├── render.yaml              # Render deployment blueprint
├── README.md
├── LEARNING_GUIDE.md
└── static/
    ├── index.html
    ├── styles.css
    ├── app.js
    ├── manifest.webmanifest
    ├── sw.js
    └── icons/
```

The frontend is served by FastAPI from `static/`. Keeping it in a separate folder is intentional: the public static-file server must not expose `main.py`, `.env`, the SQLite database, or deployment configuration.

When replacing an earlier copy of the project, remove the old root-level `index.html`, `styles.css`, `app.js`, `sw.js`, `manifest.webmanifest`, the old root `icons/` folder, and any old `frontend/` folder after extracting this archive. The current frontend files belong in `static/`; do not delete the new `static/` folder.

## Local development in a Codespace

Open the repository in a Codespace terminal (not the github.dev editor). In the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Use an API project/key managed by a parent/guardian or teacher with their permission. API requests may incur charges, so agree on a usage limit before testing. Add the private key to `.env`:

```env
GEMINI_API_KEY=your_private_api_key
GEMINI_MODEL=gemini-3.8-flash
DATABASE_URL=
```

The default model is configurable. If your API project does not have access to it, set `GEMINI_MODEL` to a vision-capable model available to your project. Do not put the key in any frontend file, commit it to GitHub, or share it in a screenshot/chat.

When `DATABASE_URL` is empty, the app uses a local SQLite file (`ai_science_lab.db`) for development. Start the application:

```bash
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

Open the forwarded port 8000 in the Codespace. The API health status is at `/api/health`, and the interactive API documentation is at `/docs`.

## Production deployment: GitHub + Render + Neon

The recommended arrangement is one Render web service serving both the frontend and backend, with Neon PostgreSQL storing conversation text. This keeps frontend and API on one HTTPS origin and avoids CORS configuration.

### 1. Create a Neon database

1. Create a PostgreSQL project in Neon.
2. Copy its pooled connection string from the Neon dashboard. Keep the password private.
3. In Render, set the environment variable `DATABASE_URL` to this connection string. It normally begins with `postgresql://` and includes `sslmode=require`. The application converts the URL to the psycopg SQLAlchemy driver format.
4. The application creates its two tables (`explorations` and `conversation_messages`) on startup.

### 2. Deploy the GitHub repository to Render

1. Push this project to GitHub. Do not commit `.env`.
2. In Render, choose **New → Blueprint** and connect the repository, or create a Python Web Service manually.
3. The included `render.yaml` supplies the build command, start command, and health-check path.
4. Add the environment variables in the Render service settings. Keep the API key and Neon connection string private:

   | Variable | Value |
   |---|---|
   | `GEMINI_API_KEY` | Your private Google Gemini API key |
   | `GEMINI_MODEL` | `gemini-3.8-flash`, or another vision-capable model available to your API project |
   | `DATABASE_URL` | The Neon PostgreSQL connection string |

5. Deploy. Open `/api/health` on the Render URL. A correctly connected database should report `database_ready: true` and `database_type: "postgresql"`; `ai_configured: true` confirms that a key is present, not that the key/model has been authenticated. Test the first real investigation to confirm API access.

If `database_type` reports SQLite in production, `DATABASE_URL` has not been set correctly. Do not rely on a Render service's local filesystem for permanent conversation storage. The included free Render service can spin down after 15 minutes without traffic and the next request may take about a minute to wake it; this is normal for the free tier.

### 3. Updates

Connect Render to the GitHub repository. Later commits to the configured branch can trigger new deployments automatically. The app does not need GitHub Pages; Render serves the static frontend and Python API together.

## Important configuration and behaviour

- `GEMINI_API_KEY` is read only by Python on the server.
- `GEMINI_MODEL` is configurable because model availability depends on the API project.
- `DATABASE_URL` selects Neon/PostgreSQL in production. Local development uses SQLite if it is empty.
- Images are checked for supported formats, size and pixel count, reoriented, resized and re-encoded. This removes EXIF metadata such as embedded GPS information. The app does not save uploaded image files to disk or Neon.
- Conversation text and the AI-generated textual analysis are stored in Neon so a current session can be restored. The browser keeps an unguessable session ID in local storage. There are no accounts or cross-device sync in this release. Use **Delete conversation** to remove the stored session from the app database.
- Gemini processes the image and conversation to generate a response. Review Google AI Studio / Gemini API data-use terms and account settings before using this with other students. Google's published pricing documentation distinguishes free and paid tiers; content handling can differ by tier. Do not upload faces, private documents or sensitive personal information.
- AI-generated science explanations can be incorrect. Verify important claims against trusted educational materials or a teacher.
- The service worker caches the app shell for offline opening. Live image analysis and chat require an internet connection.
- Camera access and PWA installation require HTTPS in production. `localhost` is allowed for local development.
- The session limit is 200 saved messages and the app applies a small per-session request-rate limit to help prevent accidental excess API usage.

## Before inviting other students

This build is intended for controlled testing. Before wider public use, add authentication or a stronger session-access model, a privacy/consent notice appropriate to your school, provider and database usage monitoring, explicit cost limits, robust rate limiting across multiple server instances, backups, and a reviewed data-retention policy. Do not invite users to upload faces, private documents, or sensitive personal data.
