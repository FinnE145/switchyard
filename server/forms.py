"""Reading a request body, bounded.

Invariant: nothing here decides who someone is or what a value means. A body
over its limit is refused while it streams in, not after it has been read whole,
so a hostile caller can't make the server hold megabytes (B's dev sign-in read
first and counted after).
"""

import json
from urllib.parse import parse_qs

#: Every form is a few short fields; the passkey JSON is a few kilobytes.
FORM_LIMIT = 8 * 1024
JSON_LIMIT = 64 * 1024


class TooLarge(Exception):
    pass


async def read_body(request, limit):
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise TooLarge
    return bytes(body)


async def read_form(request):
    """The form's fields as {name: first value}; {} for a body that is too large."""
    try:
        body = await read_body(request, FORM_LIMIT)
    except TooLarge:
        return {}
    parsed = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {name: values[0] for name, values in parsed.items()}


async def read_form_lists(request):
    """Like `read_form` but every value of every field (checkbox groups)."""
    try:
        body = await read_body(request, FORM_LIMIT)
    except TooLarge:
        return {}
    return parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)


async def read_json(request):
    """The JSON object sent, or None when it is too large, not JSON or not an object."""
    try:
        data = json.loads(await read_body(request, JSON_LIMIT))
    except (TooLarge, ValueError):
        return None
    return data if isinstance(data, dict) else None
