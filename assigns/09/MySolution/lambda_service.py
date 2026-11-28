"""Same-origin HTTP relay to the independent Assignment 7 LAMBDA3 process."""
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from flask import Response, jsonify


def forward_rpc(url: str, body: bytes):
    upstream = Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(upstream, timeout=10) as reply:
            return Response(reply.read(), status=reply.status, content_type="application/json")
    except HTTPError as error:
        with error:
            return Response(error.read(), status=error.code, content_type="application/json")
    except (URLError, OSError, HTTPException):
        return jsonify(error={"code": "service_unavailable", "message": "LAMBDA3 service unavailable"}), 503
