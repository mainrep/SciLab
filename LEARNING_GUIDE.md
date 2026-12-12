# Understanding AI Science Lab

This guide explains the main parts of the application so you can maintain and extend it rather than treating the code as a black box.

## 1. The request flow

```text
Browser (static/index.html + app.js)
        │
        │ photo + optional description + learning level
        ▼
FastAPI (main.py)
        │
        ├── validates and re-encodes photo with Pillow
        │
        ├── sends image/text to NVIDIA Chat Completions API
        │
        └── saves the generated analysis and conversation text
                  │
                  ▼
             Neon PostgreSQL
```

Follow-up messages travel from the browser to `/api/explorations/{id}/messages`. The backend loads the saved conversation context from the database, adds the new learner message, calls the NVIDIA Chat Completions API and saves the reply. The browser never contacts NVIDIA directly.

## 2. Frontend

- `static/index.html` defines the upload screen, camera dialog and conversation view.
- `static/styles.css` controls layout and responsive appearance.
- `static/app.js` connects buttons to behaviour: camera permission, photo selection, drag-and-drop, API requests, rendering messages and restoring the current session.
- `static/manifest.webmanifest` and `static/sw.js` define install metadata and app-shell caching.

Model-generated text is inserted with `textContent`, not `innerHTML`. This prevents generated text from being interpreted as HTML or JavaScript.

## 3. Backend

`main.py` contains the FastAPI routes:

| Route | Purpose |
|---|---|
| `GET /api/health` | Reports whether the AI key and database are configured |
| `POST /api/explorations` | Analyses a photo or written object description and creates a saved investigation |
| `GET /api/explorations/{id}` | Restores a saved investigation |
| `POST /api/explorations/{id}/messages` | Continues the AI conversation |
| `DELETE /api/explorations/{id}` | Deletes the session and its stored messages |

`SYSTEM_PROMPT` defines the AI's teaching behaviour. `ANALYSIS_SCHEMA` defines the first response's data structure. The AI chooses concepts dynamically from the supplied image or description. No object-specific answers are written in the frontend.

## 4. Image processing

`image_data_url()` uses Pillow to:

1. Confirm the file is a supported JPEG, PNG or WEBP image.
2. Enforce the upload and pixel limits.
3. Correct image orientation.
4. Resize large images.
5. Re-encode as JPEG, which discards embedded EXIF metadata.
6. Convert the processed image into a Base64 data URL for the NVIDIA Chat Completions API.

The original image is held in memory for the request and is not saved in the application database or filesystem.

## 5. AI integration

`call_nvidia()` sends an authenticated HTTP request to `https://integrate.api.nvidia.com/v1/chat/completions`. The API key is read from `NVIDIA_API_KEY` in the backend environment. The initial request uses Structured Outputs so the backend receives a predictable object containing the object name, visible observations, Physics connections and a starter question. Follow-up requests use regular text responses so the learner can have a natural conversation.

`NVIDIA_MODEL` is configurable. The default is `nvidia/nemotron-3.5-super-vl-120b-a12b`. NVIDIA API access and usage limits are controlled by the NVIDIA account, not by the code.

## 6. Database

The SQLAlchemy models are:

- `Exploration`: the session ID, title, explanation level and timestamps.
- `ConversationMessage`: the ordered user/assistant messages. The first assistant message also stores the structured AI analysis payload so the interface can rebuild the concept cards after a refresh.

Neon PostgreSQL is used when `DATABASE_URL` is set. An empty `DATABASE_URL` selects a local SQLite file for development. The API does not need a manual SQL migration for a fresh database; it creates the tables at startup. If the schema changes later, introduce migrations rather than relying on `create_all` to alter existing tables.

## 7. Safe changes to make later

- Change teaching style or learning-path behaviour in `SYSTEM_PROMPT` and test it using different kinds of everyday object images.
- Change the first-analysis fields in `ANALYSIS_SCHEMA` and `InitialAnalysis` together. Update the frontend's `makeMessageElement()` to render any new fields.
- Adjust image size and upload limits in the configuration section of `main.py` and the matching browser limit in `static/app.js`.
- Add new database fields by creating a migration before deploying the change to an existing Neon database.
- Keep keys and connection strings in environment variables. Never add them to frontend code, Git commits or screenshots.

## 8. Test checklist

1. Upload a clear photo and confirm the AI identifies it cautiously and suggests relevant Physics concepts.
2. Try a description-only investigation.
3. Try a blurry or ambiguous photo and confirm the AI communicates uncertainty instead of inventing details.
4. Try an unrelated image and confirm the AI can say that it is not a useful Physics object.
5. Ask follow-up questions, ask for a simpler explanation, and answer a prediction question.
6. Refresh the page and confirm the latest session restores.
7. Delete the session and confirm it no longer restores.
8. Test camera permission, camera denial fallback, gallery selection, drag-and-drop, invalid formats and files larger than 5 MB.
9. Turn off the network after the first visit: the app shell should open, but live AI calls should not be made.
10. Check `/api/health` before testing the live AI connection. Confirm both `ai_configured` and `database_ready` are true.


NVIDIA's hosted trial endpoint may log prompts and responses according to its trial terms. Avoid uploading confidential information or personal data, and review NVIDIA's current data policies before inviting other students.
