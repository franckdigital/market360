from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler


class BusinessError(Exception):
    """Erreur de règle de gestion, renvoyée en 400 avec un message lisible."""

    def __init__(self, message, code='regle_gestion', status_code=400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


def api_exception_handler(exc, context):
    if isinstance(exc, BusinessError):
        return Response({'detail': exc.message, 'code': exc.code}, status=exc.status_code)
    if isinstance(exc, DjangoValidationError):
        msg = '; '.join(exc.messages) if hasattr(exc, 'messages') else str(exc)
        return Response({'detail': msg}, status=status.HTTP_400_BAD_REQUEST)
    if isinstance(exc, IntegrityError):
        return Response({'detail': "Opération refusée : contrainte d'unicité ou d'intégrité violée."},
                        status=status.HTTP_400_BAD_REQUEST)
    response = exception_handler(exc, context)
    if response is not None and isinstance(response.data, dict) and 'detail' not in response.data:
        # Aplatit le premier message d'erreur de validation pour l'affichage
        first = next(iter(response.data.items()), None)
        if first:
            field, msgs = first
            msg = msgs[0] if isinstance(msgs, list) and msgs else msgs
            response.data['detail'] = f'{field} : {msg}' if field != 'non_field_errors' else str(msg)
    return response
