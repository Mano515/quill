"""Middlewares : traduisent les erreurs de lecture PDF et les uploads trop volumineux en réponses HTTP explicites."""

import os

import fitz
import pypdf.errors
from fastapi import Request
from fastapi.responses import JSONResponse
from pdfminer.pdfdocument import PDFEncryptionError
from pdfplumber.utils.exceptions import PdfminerException
from starlette.middleware.base import BaseHTTPMiddleware

MAX_UPLOAD_BYTES = int(os.environ.get("QUILL_MAX_UPLOAD_MB", "50")) * 1024 * 1024

# Message renvoyé par PyMuPDF quand on accède au contenu d'un PDF chiffré sans l'avoir authentifié.
_FITZ_ENCRYPTED_MESSAGE = "document closed or encrypted"


class MaxUploadSizeMiddleware(BaseHTTPMiddleware):
    """Rejette les requêtes dont le corps annoncé dépasse la taille acceptée, avant de le lire."""

    async def dispatch(self, request: Request, call_next):
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                too_large = int(content_length) > MAX_UPLOAD_BYTES
            except ValueError:
                too_large = False
            if too_large:
                return JSONResponse(
                    {"detail": f"Fichier trop volumineux (maximum {MAX_UPLOAD_BYTES // (1024 * 1024)} Mo)"},
                    status_code=413,
                )
        return await call_next(request)


class PdfErrorMiddleware(BaseHTTPMiddleware):
    """Convertit les erreurs de lecture PyMuPDF/pypdf en réponses 400 explicites plutôt qu'en 500."""

    async def dispatch(self, request: Request, call_next):
        try:
            return await call_next(request)
        except pypdf.errors.FileNotDecryptedError:
            return JSONResponse({"detail": "Le PDF est protégé par un mot de passe."}, status_code=400)
        except pypdf.errors.PdfReadError:
            return JSONResponse({"detail": "Le fichier PDF est illisible ou corrompu."}, status_code=400)
        except fitz.FileDataError:
            return JSONResponse({"detail": "Le fichier PDF est illisible ou corrompu."}, status_code=400)
        except PdfminerException as exc:
            if isinstance(exc.args[0] if exc.args else None, PDFEncryptionError):
                return JSONResponse({"detail": "Le PDF est protégé par un mot de passe."}, status_code=400)
            return JSONResponse({"detail": "Le fichier PDF est illisible ou corrompu."}, status_code=400)
        except ValueError as exc:
            if str(exc) == _FITZ_ENCRYPTED_MESSAGE:
                return JSONResponse({"detail": "Le PDF est protégé par un mot de passe."}, status_code=400)
            raise
