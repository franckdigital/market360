import threading

_local = threading.local()


def get_current_request():
    return getattr(_local, 'request', None)


def get_client_ip(request):
    if request is None:
        return None
    fwd = request.META.get('HTTP_X_FORWARDED_FOR')
    return fwd.split(',')[0].strip() if fwd else request.META.get('REMOTE_ADDR')


class RequestContextMiddleware:
    """Mémorise la requête courante (utilisée par la journalisation d'audit)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        _local.request = request
        try:
            return self.get_response(request)
        finally:
            _local.request = None
