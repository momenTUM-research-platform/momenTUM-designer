# momenTUM Study Designer

The momenTUM Study Designer is a browser-based editor for ecological momentary assessment (EMA) studies. Researchers can configure questionnaires and psychomotor vigilance tasks (PVT), set assessment schedules, and inspect the study flow and calendar before sharing it.

The React and TypeScript frontend uses Vite. The FastAPI backend stores study definitions and mobile responses in MongoDB. The editor can upload studies and produce enrollment links and QR codes for the momenTUM app. It also supports REDCap project creation and manual export as ODM XML.

## Local development

Use Python 3.11, Node.js and npm, and a reachable development MongoDB instance. Copy `backend/.env.example` to `backend/.env` and set `MONGO_URL` and `MONGO_DB`. Supply the REDCap URL and super API token for REDCap operations. The settings loader also expects the `HUGGINGFACE_TOKEN` and `OPENAI_API_KEY` entries.

From the repository root, start the API in one terminal:

```sh
cd backend
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn main:app --reload --port 8000
```

Start the frontend from the repository root in another terminal:

```sh
cd frontend
npm ci
npm run dev
```

Open `http://localhost:3200`. API documentation is at `http://localhost:8000/docs`, and `/health` on the API checks MongoDB connectivity. Run `npm run build` from `frontend/` for the production bundle. Run `python -m pytest` from `backend/` with the virtual environment active and a disposable MongoDB database whose name contains `dev` or `test` for integration tests.

## Study generation prototype

**Generate Study** sends a text description to `POST /api/v2/nlp/generate-study`. The backend sends the prompt to OpenAI, validates the resulting blueprint, and compiles it into a study draft. Set `OPENAI_API_KEY` to use this feature. Review generated questions and schedules in the editor before uploading a study.

## Citation and license

The frontend builds on the original momenTUM survey designer with contributions from Blen Assefa, Constantin Goeldel, and Marco Ma. Manuel Spitschan supervised the project. [Original survey designer](https://github.com/momenTUM-research-platform/momenTUM-json-maker)

See [CITATION.cff](CITATION.cff) for citation metadata and [LICENSE](LICENSE) for the GNU General Public License v3.0.
