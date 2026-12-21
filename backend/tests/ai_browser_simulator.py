from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse


def create_ai_browser_app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def page() -> str:
        return """<!doctype html><html><head><title>Synthetic AI Submission</title></head>
<body>
  <h1>Start Submission</h1>
  <form>
    <label for="title">Manuscript Title</label>
    <input id="title" name="title" required>
    <label for="country">Country</label>
    <select id="country" name="country">
      <option value="">Please select</option>
      <option value="CN">China</option>
    </select>
    <label for="manuscript">Manuscript File</label>
    <input id="manuscript" name="manuscript" type="file" required>
  </form>
  <button id="continue" type="button">Continue</button>
  <section data-ai-review="true" id="review">Review: Synthetic title; main.pdf</section>
  <div data-uploaded-file id="uploaded"></div>
  <iframe src="/frame" title="Additional details"></iframe>
</body></html>"""

    @app.get("/", response_class=HTMLResponse)
    @app.get("/start", response_class=HTMLResponse)
    @app.get("/draft/{draft_id}", response_class=HTMLResponse)
    async def submission_page():
        return page()

    @app.get("/frame", response_class=HTMLResponse)
    async def frame():
        return """<!doctype html><html><body>
        <label for="frame-keyword">Frame Keyword</label>
        <input id="frame-keyword" name="frame_keyword">
        </body></html>"""

    @app.get("/cross-origin", response_class=HTMLResponse)
    async def cross_origin():
        return """<!doctype html><html><body><h1>Cross origin</h1>
        <iframe src="https://unapproved.invalid/frame"></iframe>
        </body></html>"""

    @app.get("/form", response_class=HTMLResponse)
    async def guarded_form():
        return """<!doctype html><html><body><h1>Guarded Form</h1>
        <form method="post" action="/redirect"><button type="submit">Sign In</button></form>
        </body></html>"""

    @app.get("/redirect")
    @app.post("/redirect")
    async def redirect():
        return RedirectResponse("https://unapproved.invalid/")

    return app
