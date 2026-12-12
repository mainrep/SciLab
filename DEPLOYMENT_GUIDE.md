# AI Science Lab — Render, Neon and NVIDIA setup

This project uses one Render web service for both the FastAPI backend and the frontend in `static/`. Neon stores investigation and conversation text. NVIDIA provides the image understanding and chat model.

## Before starting

- Keep the repository structure unchanged: `main.py`, `requirements.txt`, `render.yaml`, and `static/` must be at the repository root as shown in `README.md`.
- Never commit `.env`, API keys, or database passwords.
- Have a parent/guardian or teacher manage the provider accounts, API key, usage limits and billing. NVIDIA's hosted trial endpoint may log inputs and outputs under its trial terms. Do not upload private or confidential information.

## A. Set up Neon PostgreSQL

1. Open the Neon Console and create a PostgreSQL project.
2. Choose a region reasonably close to the Render service region. The project region is selected when creating the project.
3. Open the project's **Connect** dialog. Select the branch, database and role you want the app to use.
4. Copy the PostgreSQL connection string. For this long-running Render web service, start with the **direct** connection string. If you later change the app to create many short-lived connections, consider Neon's pooled connection string.
5. Keep the connection string private. It contains the database password. Do not put it in GitHub, source code, screenshots or chat.
6. You do not need to create tables manually. On startup, this application creates `explorations` and `conversation_messages` if they do not already exist.

The connection string should begin with `postgresql://` and normally include `sslmode=require`. The application converts it to the SQLAlchemy psycopg driver format automatically.

## B. Prepare GitHub

1. In the Codespace, make sure the updated project files are at the repository root. Keep the `static/` directory and everything inside it.
2. Check that `.gitignore` contains `.env`, `.env.*`, and `!.env.example`.
3. Create `.env` locally from `.env.example` for Codespaces testing. Put the NVIDIA key in `NVIDIA_API_KEY`; leave `DATABASE_URL` empty for local SQLite, or use a separate Neon test database if you want to test PostgreSQL before deployment.
4. Run `git status`. Confirm `.env` is not listed.
5. Commit and push the project to your GitHub repository. Include `.env.example`, not `.env`.

## C. Deploy to Render using the included Blueprint

1. Sign in to Render and connect your GitHub account if you have not already.
2. In the Render dashboard choose **New → Blueprint**.
3. Select the repository containing this project's root-level `render.yaml` and choose the branch you want to deploy.
4. Review the Blueprint. It defines one Python web service named `ai-science-lab`, installs `requirements.txt`, starts `uvicorn main:app`, and checks `/api/health`.
5. When prompted for the secret `NVIDIA_API_KEY`, enter the NVIDIA API key privately in Render. Do not put it in `render.yaml`.
6. Finish creating the Blueprint and wait for the first deployment to complete.

If the service already exists and you are updating it, open the service in Render → **Environment** and add or update the variables there. Render only prompts for `sync: false` values during initial Blueprint creation; add later secrets manually.

## D. Confirm Render environment variables

In Render, open the `ai-science-lab` web service → **Environment**. Confirm these three variables exist:

| Key | Value |
|---|---|
| `NVIDIA_API_KEY` | Your private NVIDIA API key |
| `NVIDIA_MODEL` | `nvidia/nemotron-3.5-super-vl-120b-a12b` |
| `DATABASE_URL` | The private Neon PostgreSQL connection string |

Save and redeploy after changing variables. The model name and NVIDIA endpoint are set in the backend; the browser never receives the API key.

## E. Test the deployed application

1. Open the Render service URL. The AI Science Lab interface should load.
2. Open `<your-render-url>/api/health`.
3. Check that `status` is `ok`, `ai_configured` is `true`, `database_ready` is `true`, and `database_type` is `postgresql`.
4. Start an investigation with a non-sensitive everyday object photo or a written description.
5. Ask a follow-up question. Refresh the page and confirm the current investigation restores.
6. Check Render → **Logs** if a request fails. Never share logs or screenshots containing secrets.

A health response with `ai_configured: true` only confirms that a key is present; it does not prove that NVIDIA has accepted the key or that the model request works. A successful image investigation and follow-up chat are the live API test.

## Troubleshooting

- **`ai_configured: false`:** add `NVIDIA_API_KEY` in Render → Environment, then redeploy.
- **`database_ready: false`:** check the `DATABASE_URL` value, password, selected Neon branch/role/database and network availability. Ensure the URL is the full connection string, not just the hostname.
- **`database_type: sqlite`:** Render has not received a usable `DATABASE_URL`; set it and redeploy. Do not use local SQLite as the production database because a hosted service's local filesystem is not persistent storage.
- **401 from NVIDIA:** the key is missing, invalid, revoked or not accepted by the NVIDIA endpoint. Replace it in Render Environment and redeploy.
- **404/model error:** check the exact model ID `nvidia/nemotron-3.5-super-vl-120b-a12b` and confirm the model is available to the NVIDIA API key/account.
- **429:** the provider's request/rate/usage limit may have been reached. Wait or have the account owner check provider usage limits.
- **502:** inspect Render logs for the provider's returned error. Do not expose credentials when sharing logs.

## Important limitations

- The app currently has no user accounts. An unguessable exploration ID is used to restore a session on the same browser/device; this is not a substitute for authentication or per-user access control.
- Conversation text is stored in Neon. Uploaded images are processed in memory and are not saved in the app database.
- NVIDIA's hosted trial endpoint has its own data-handling terms. Review them before inviting other students.
- AI explanations may be inaccurate. Check important science claims against trusted educational sources or a teacher.
