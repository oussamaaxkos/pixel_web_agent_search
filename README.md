# PixelRAG Research

PixelRAG Research pairs the existing Python research agent with a React search
interface. Search answers include source links and screenshots captured by
PixelRAG's visual browsing tools.

## Run locally

1. Make sure `.env` contains the `GROQ_API_KEY` used by `agent11.py`.
2. Start the app from this folder:

   ```powershell
   .\.venv\Scripts\python.exe web_app.py
   ```

3. Open <http://127.0.0.1:8000>.

The backend uses Python's standard-library HTTP server, so it does not need
FastAPI or a separate Node.js build step. React is loaded from unpkg in the
browser. Keep the server running while using the interface.
