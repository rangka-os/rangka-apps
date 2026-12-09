"""Shared helpers of the open portal pages scenarios (rangka-os contract 0109): catalogue and intake pages reached by
open links, /p/<org>/<page>[/@<slug>]. Every name 0109 left open is kept here, so a rename in the kernel changes one file.
"""
import json
import time
import urllib.error
import urllib.request

FORM_KEY = "form"                      # signed token from GET {base}/data, valid 10 min, refused sooner than 2 s: 400 portal_form_stale
HONEYPOT_KEY = "website"               # non-empty: 201, nothing created
INTAKE_SUBMIT = "{base}/submit"        # answers 201 {thanks}
RECEIPT_CANCEL = "{receipt_url}/cancel"
INTAKE_REFUSED = "intake_refused"      # 409
PORTAL_REQUIRED = "portal_required"    # 400, with an Idempotency-Key
PORTAL_FIELD_VALUE = "portal_field_value"  # 400
OPEN_PATH = "/api/v1/portal/{page}/open"   # 201 new link, 200 reopened


class Visitor:
    """A client with no session at its own address: the kernel reads X-Forwarded-For from a trusted proxy."""

    def __init__(self, base, ip):
        self.base = base
        self.ip = ip

    def _send(self, method, path, body=None, key=None, accept="application/json"):
        headers = {"X-Forwarded-For": self.ip, "Accept": accept}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if key:
            headers["Idempotency-Key"] = key
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def call(self, method, path, body=None, key=None):
        st, raw, h = self._send(method, path, body, key)
        try:
            return st, json.loads(raw or b"null"), h
        except ValueError:
            return st, raw.decode("utf-8", "replace"), h

    def html(self, path):
        st, raw, h = self._send("GET", path, accept="text/html")
        return st, raw.decode("utf-8", "replace"), h


def trust_local_proxy(m, site):
    """The kernel of `site` starts with RANGKA_TRUSTED_PROXIES=127.0.0.1, so each Visitor has its own address buckets (0109 section 5)."""
    prev = m.SITE_ENV.get(site)

    def env():
        e = dict(prev() if prev else {})
        e["RANGKA_TRUSTED_PROXIES"] = "127.0.0.1"
        return e
    m.SITE_ENV[site] = env


def field_names(model_meta):
    """The field names of one model out of GET /api/v1/meta."""
    return {f["name"] for f in (model_meta or {}).get("fields", [])}


def fresh_form(v, base):
    """The form token of `base`'s page data, after waiting out the 2 s floor (0109 section 5: 400 portal_form_stale sooner)."""
    form = v.call("GET", base + "/data")[1]["form"]
    time.sleep(2.1)
    return form


def create(v, base, lines, visitor=None, fulfilment=None, address=None, honeypot=False, wait=True, key=None, form=None, **extra):
    """POST {base}/order as visitor `v` with a form token (a fresh one unless `form` is given; wait=False skips the 2 s sleep).
    Extra keyword arguments go into the body as given, so a test can try to push a price or a status. Returns (status, body, headers)."""
    if form is None:
        if wait:
            form = fresh_form(v, base)
        else:
            form = v.call("GET", base + "/data")[1]["form"]
    body = {"lines": lines, FORM_KEY: form}
    if visitor is not None:
        body["visitor"] = visitor
    if fulfilment is not None:
        body["fulfilment"] = fulfilment
    if address is not None:
        body["address"] = address
    if honeypot:
        body[HONEYPOT_KEY] = "http://spam.example"
    body.update(extra)
    return v.call("POST", base + "/order", body, key=key)


def err(r):
    """The error code of a refused answer."""
    return ((r or {}).get("error") or {}).get("code") if isinstance(r, dict) else None


def header(h, name):
    """A response header by name, whatever its case."""
    low = name.lower()
    return next((v for k, v in (h or {}).items() if k.lower() == low), "")
