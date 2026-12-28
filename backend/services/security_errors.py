"""Public budget and accounting errors."""

from fastapi.responses import JSONResponse

USAGE_UNAVAILABLE_MESSAGE = 'Kalmex could not finish this reply. Try again in a moment.'


SPENDING_CAP_MESSAGE = 'This business reached its monthly spending cap. An owner or admin can raise it in Usage and spending.'


class UsageUnavailable(RuntimeError):
    code = 'usage_reservation_unavailable'

    def __init__(self):
        super().__init__(USAGE_UNAVAILABLE_MESSAGE)


def install(app):
    from services.usage.ledger import SpendingCapReached

    async def paused(request, exc):
        return JSONResponse({'error': 'spending_cap', 'reason': 'budget', 'paused': True,
                             'code': 'spending_cap', 'detail': SPENDING_CAP_MESSAGE}, status_code=402)

    async def unavailable(request, exc):
        return JSONResponse({'code': exc.code, 'detail': USAGE_UNAVAILABLE_MESSAGE}, status_code=503)

    app.add_exception_handler(SpendingCapReached, paused)
    app.add_exception_handler(UsageUnavailable, unavailable)
