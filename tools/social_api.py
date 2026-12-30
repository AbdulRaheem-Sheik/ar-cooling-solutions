"""Talk to the website's social posts API (used by tools/make_social_posts.py).

Standard library only, so the posting task needs nothing extra to send a post.

    AR_SOCIAL_API_URL     the website (default https://arcooling.in; http://127.0.0.1:8080 to
                          try it on a local serve.py). Must be https://; plain http:// is
                          refused except for 127.0.0.1, localhost and [::1]. Redirects are
                          never followed (the token would go with them), so use the exact
                          address, without www.
    AR_SOCIAL_API_TOKEN   the secret token. Kept in the posting task's secret settings, never
                          in a file in git. It is sent only in the Authorization header and
                          never printed.

    python tools/social_api.py list
    python tools/social_api.py delete <id>
"""

import json
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_URL = "https://arcooling.in"


class ApiError(Exception):
    """Something went wrong; the message is safe to print (it never contains the token)."""


# Plain http is only allowed to this computer, for testing against a local serve.py. Anywhere
# else the token would cross the internet unencrypted.
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def check_url(url):
    """The address with no trailing slash, or ApiError if it is not https:// (or local http)."""
    url = url.strip().rstrip("/")
    try:
        parts = urllib.parse.urlsplit(url)
        scheme, host = parts.scheme.lower(), (parts.hostname or "")
    except ValueError:
        scheme = host = ""
    if scheme == "https" and host:
        return url
    if scheme == "http" and host in LOCAL_HOSTS:
        return url
    raise ApiError(f"AR_SOCIAL_API_URL must start with https:// (got {url!r}). Plain http:// is "
                   "allowed only for http://127.0.0.1, http://localhost or http://[::1], because "
                   "the token would otherwise be sent unencrypted.")


def base_url():
    return check_url(os.environ.get("AR_SOCIAL_API_URL") or DEFAULT_URL)


class NoRedirects(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect. urllib would copy the token to the new address and turn a POST
    into a GET, which can look like success although nothing was saved (e.g. www. -> 301)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None   # urllib then raises HTTPError with the 3xx code, handled in call()


OPENER = urllib.request.build_opener(NoRedirects)


def token():
    value = os.environ.get("AR_SOCIAL_API_TOKEN", "").strip()
    if not value:
        raise ApiError("AR_SOCIAL_API_TOKEN is not set. Put the token in the posting task's secret "
                       "settings (environment variable), never in a file.")
    return value


def multipart(fields, files):
    """(body, content type) for a form upload: fields {name: text}, files {name: (filename, bytes)}."""
    boundary = f"----ar-cooling-{secrets.token_hex(12)}"
    parts = []
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
                     + value.encode("utf-8") + b"\r\n")
    for name, (filename, data) in files.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                     f"Content-Type: image/jpeg\r\n\r\n".encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def call(method, path, body=None, content_type=None):
    """(HTTP status, JSON answer) from the API. Refusals (4xx) are answers, not errors."""
    headers = {"Authorization": f"Bearer {token()}", "Accept": "application/json",
               "User-Agent": "ar-cooling-posting-task"}
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(base_url() + path, data=body, headers=headers, method=method)
    try:
        with OPENER.open(request, timeout=60) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        if 300 <= error.code < 400:
            raise ApiError(f"{base_url()} answered with a redirect (HTTP {error.code}) to "
                           f"{error.headers.get('Location', '?')}. Nothing was sent on. Set "
                           "AR_SOCIAL_API_URL to the exact address, e.g. https://arcooling.in "
                           "(no www., no http://).") from None
        status, raw = error.code, error.read()
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ApiError(f"Could not reach {base_url()} ({getattr(error, 'reason', error)}). Is the address "
                       "allowed in the task's network settings?") from None
    try:
        return status, json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        return status, {"ok": False, "message": f"The server sent an unexpected answer (HTTP {status})."}


def send(post, card_path, square_path):
    """Create a post with its two pictures. 201 = saved; 409 = that id is already used (after
    a dropped connection this usually means the first try was saved: check with list_posts)."""
    body, content_type = multipart({"post": json.dumps(post, ensure_ascii=False)},
                                   {"card": ("card.jpg", Path(card_path).read_bytes()),
                                    "square": ("square.jpg", Path(square_path).read_bytes())})
    return call("POST", "/api/social/posts", body, content_type)


def list_posts():
    return call("GET", "/api/social/posts")


def delete(post_id):
    return call("DELETE", f"/api/social/posts/{urllib.request.quote(post_id, safe='')}")


def show(status, answer):
    """Print the server's answer (which never contains the token). 0 if it worked, else 1."""
    print(f"HTTP {status}")
    print(json.dumps(answer, indent=2, ensure_ascii=False))
    return 0 if status < 300 else 1


def main(argv):
    try:
        if len(argv) >= 2 and argv[1] == "list":
            return show(*list_posts())
        if len(argv) == 3 and argv[1] == "delete":
            return show(*delete(argv[2]))
    except ApiError as error:
        print(error, file=sys.stderr)
        return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
