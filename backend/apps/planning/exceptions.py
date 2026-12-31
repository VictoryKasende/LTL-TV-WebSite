"""Toutes les erreurs de l'API ont la même forme :

    {"error": {"code": "not_found", "message": "Message lisible en français"}}

L'app Flutter affiche directement `message` à l'utilisateur.
"""

from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.views import exception_handler

_MESSAGES = {
    "not_authenticated": "Votre session a expiré. Reconnectez-vous.",
    "authentication_failed": "Votre session a expiré. Reconnectez-vous.",
    "permission_denied": "Vous n'avez pas le droit de faire cela.",
    "not_found": "Élément introuvable.",
    "method_not_allowed": "Action non disponible.",
    "throttled": "Trop de tentatives. Réessayez dans une minute.",
}


class ApiError(APIException):
    def __init__(self, message, code="bad_request", status_code=status.HTTP_400_BAD_REQUEST):
        self.status_code = status_code
        super().__init__(detail=message, code=code)


def task_items(request):
    """Les tâches envoyées par quelqu'un qui coche les siennes : une liste d'objets, ou rien.

    Sans ce contrôle, « tasks »: 5 ou ["x"] donnaient une erreur 500.
    """
    items = request.data.get("tasks") if isinstance(request.data, dict) else None
    if items is None:
        return []
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ApiError("« tasks » doit être une liste d'objets.", code="invalid")
    return items


def _first_message(detail):
    if isinstance(detail, dict):
        for field, value in detail.items():
            msg = _first_message(value)
            return msg if field == "non_field_errors" else f"{field} : {msg}"
    if isinstance(detail, list) and detail:
        return _first_message(detail[0])
    return str(detail)


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, ValidationError):
        code, message = "invalid", _first_message(exc.detail)
    else:
        codes = exc.get_codes() if hasattr(exc, "get_codes") else "error"
        code = codes if isinstance(codes, str) else "error"
        message = _MESSAGES.get(code) if not isinstance(exc, ApiError) else None
        message = message or _first_message(getattr(exc, "detail", str(exc)))
        if code == "throttled" and getattr(exc, "wait", None):
            minutes = max(1, round(exc.wait / 60))
            message = "Trop de demandes. Réessayez dans " + (
                "une minute." if minutes == 1 else f"{minutes} minutes.")
    response.data = {"error": {"code": code, "message": message}}
    return response
