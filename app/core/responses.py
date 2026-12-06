from pydantic import BaseModel


class ErrorResponse(BaseModel):
    detail: str


def err_response(status_code: int, description: str) -> dict:
    return {status_code: {"model": ErrorResponse, "description": description}}


AUTH_401 = err_response(401, "missing, expired, or invalid authentication token")
FORBIDDEN_403 = err_response(
    403, "The authenticated user is not permitted to perform this operation"
)
NOT_FOUND_404 = err_response(404, "The requested organization or member was not found")
CONFLICT_409 = err_response(
    409, "The request conflicts with the current organization state"
)
RATE_429 = err_response(429, "Rate limit exceeded")
STALE_UPDATE_DETAIL = (
    "This resource has changed since it was read. Reload it and retry."
)
