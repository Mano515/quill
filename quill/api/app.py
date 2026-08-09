"""Quill FastAPI application."""

import os
import pathlib

import fitz
import pypdf.errors
from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pdfplumber.utils.exceptions import PdfminerException

from quill.api.auth import API_KEY, require_key
from quill.api.routes import annotations, basic, convert, edit, extraction, forms, ocr, security, sign

app = FastAPI(
    title="Quill PDF API",
    description="Complete PDF editing and processing API",
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Uploads above this size are rejected before any PDF library ever touches them.
MAX_UPLOAD_MB = int(os.environ.get("QUILL_MAX_UPLOAD_MB", "50"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024

_PDF_UNREADABLE = "The uploaded file is not a valid or readable PDF."
_PDF_PASSWORD_PROTECTED = "The PDF is password-protected — decrypt it first (see /security/decrypt)."


@app.middleware("http")
async def _limit_upload_size(request: Request, call_next):
    content_length = request.headers.get("content-length")
    if content_length is not None and int(content_length) > MAX_UPLOAD_BYTES:
        return JSONResponse(
            {"detail": f"Uploaded content exceeds the {MAX_UPLOAD_MB} MB limit."},
            status_code=413,
        )
    return await call_next(request)


@app.exception_handler(pypdf.errors.FileNotDecryptedError)
async def _pypdf_password_protected(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": _PDF_PASSWORD_PROTECTED}, status_code=422)


@app.exception_handler(pypdf.errors.PdfReadError)
async def _pypdf_unreadable(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": _PDF_UNREADABLE}, status_code=422)


@app.exception_handler(fitz.FileDataError)
async def _fitz_unreadable(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": _PDF_UNREADABLE}, status_code=422)


@app.exception_handler(PdfminerException)
async def _pdfplumber_unreadable(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": _PDF_UNREADABLE}, status_code=422)


@app.exception_handler(ValueError)
async def _fitz_encrypted(request: Request, exc: ValueError) -> JSONResponse:
    # PyMuPDF raises a bare ValueError when a page's content stream can't be
    # decoded because the document is encrypted — anything else propagates
    # unchanged so it still surfaces as a 500 like before.
    if str(exc) == "document closed or encrypted":
        return JSONResponse({"detail": _PDF_PASSWORD_PROTECTED}, status_code=422)
    raise exc


_auth = Depends(require_key)

app.include_router(basic.router, dependencies=[_auth])
app.include_router(security.router, dependencies=[_auth])
app.include_router(annotations.router, dependencies=[_auth])
app.include_router(extraction.router, dependencies=[_auth])
app.include_router(forms.router, dependencies=[_auth])
app.include_router(convert.router, dependencies=[_auth])
app.include_router(ocr.router, dependencies=[_auth])
app.include_router(sign.router, dependencies=[_auth])
app.include_router(edit.router, dependencies=[_auth])


@app.get("/health")
async def health():
    return {"status": "ok", "service": "Quill PDF API", "v": 2}


@app.post("/edit/text-spans", dependencies=[_auth])
async def text_spans(file: UploadFile = File(...), page: int = Form(1)):
    data = await file.read()
    doc = fitz.open(stream=data, filetype="pdf")
    try:
        if page < 1 or page > len(doc):
            return JSONResponse({"spans": []})
        pg = doc[page - 1]
        spans = []
        for block in pg.get_text("dict")["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block["lines"]:
                for span in line["spans"]:
                    text = span.get("text", "").strip()
                    if not text:
                        continue
                    bb = span["bbox"]
                    spans.append({"text": text, "x0": bb[0], "y0": bb[1], "x1": bb[2], "y1": bb[3]})
        return JSONResponse({"spans": spans})
    finally:
        doc.close()


@app.post("/auth/login")
async def login(body: dict):
    """Exchange a key for confirmation — used by the UI login form."""
    import secrets as _s
    key = body.get("key", "")
    if not _s.compare_digest(key, API_KEY):
        return JSONResponse({"ok": False}, status_code=401)
    return {"ok": True}


_static = pathlib.Path(__file__).parent.parent / "static"
app.mount("/static", StaticFiles(directory=str(_static)), name="static")


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def ui():
    return (_static / "index.html").read_text(encoding="utf-8")
