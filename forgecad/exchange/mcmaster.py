# SPDX-License-Identifier: AGPL-3.0-or-later
"""McMaster-Carr parts by part number, through McMaster-Carr's Product Information API.

The API is for customers McMaster-Carr has approved: they issue a client certificate
(with its password) that goes with every request, and an account user name and password
that log in for a 24-hour token. ForgeCAD subscribes to the part, reads its description,
specifications and links, and downloads its 3-D STEP model, which is then imported like
any STEP file. Behaviour follows McMaster-Carr's published API help page
(https://www.mcmaster.com/help/api); nothing of theirs is copied.

Uses the standard library for HTTP. A certificate in PKCS#12 form (.pfx / .p12) is opened
with the `cryptography` package; a PEM certificate needs nothing extra.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from forgecad.core.errors import ForgeCadError

API = "https://api.mcmaster.com"


class McMasterError(ForgeCadError):
    pass


def check_part_number(text: str) -> str:
    part = text.strip().upper()
    if not re.fullmatch(r"[0-9A-Z][0-9A-Z-]{2,19}", part):
        raise McMasterError(f"'{text.strip()}' does not look like a McMaster-Carr part number (e.g. 91251A540).")
    return part


def ssl_context(cert_path: str, cert_password: str) -> ssl.SSLContext:
    """A TLS context presenting the customer's client certificate (PEM or PKCS#12)."""
    if not cert_path:
        raise McMasterError("Choose the client certificate McMaster-Carr sent you (Tools > McMaster-Carr Settings).")
    if not os.path.isfile(cert_path):
        raise McMasterError(f"The client certificate '{cert_path}' was not found.")
    ctx = ssl.create_default_context()
    if cert_path.lower().endswith((".pfx", ".p12")):
        try:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.serialization import pkcs12
        except ImportError:
            raise McMasterError("Opening a .pfx certificate needs the 'cryptography' package: "
                                "pip install cryptography.") from None
        try:
            with open(cert_path, "rb") as fh:
                key, cert, extra = pkcs12.load_key_and_certificates(fh.read(), (cert_password or "").encode() or None)
        except ValueError:
            raise McMasterError("The certificate's password is wrong, or the file is not a certificate.") from None
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        pem += cert.public_bytes(serialization.Encoding.PEM)
        for c in extra or []:
            pem += c.public_bytes(serialization.Encoding.PEM)
        fd, tmp = tempfile.mkstemp(suffix=".pem")         # readable by this user only, removed at once
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(pem)
            ctx.load_cert_chain(tmp)
        finally:
            os.remove(tmp)
    else:
        try:
            ctx.load_cert_chain(cert_path, password=cert_password or None)
        except (ssl.SSLError, OSError):
            raise McMasterError("The certificate could not be opened: check the file and its password.") from None
    return ctx


class McMasterClient:
    def __init__(self, username: str, password: str, cert_path: str = "", cert_password: str = "",
                 base: str = API, context: ssl.SSLContext | None = None, timeout: float = 60.0):
        if not username or not password:
            raise McMasterError("Enter your McMaster-Carr user name and password.")
        self.username, self.password, self.base, self.timeout = username, password, base.rstrip("/"), timeout
        self.context = context if context is not None or base.startswith("http://") else \
            ssl_context(cert_path, cert_password)
        self.token, self.expires = "", 0.0

    # ---- plumbing ---------------------------------------------------------------------------
    def _call(self, method: str, path: str, body: dict | None = None, raw: bool = False, auth: bool = True):
        if auth and (not self.token or time.time() > self.expires - 60):
            self.login()
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if auth:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self.context) as resp:
                payload = resp.read()
                if raw:
                    return payload
                return json.loads(payload.decode()) if payload else {}
        except urllib.error.HTTPError as exc:
            detail = {}
            try:
                detail = json.loads(exc.read().decode() or "{}")
            except ValueError:
                pass
            raise McMasterError(_plain(exc.code, detail)) from None
        except urllib.error.URLError as exc:
            raise McMasterError(f"Could not reach McMaster-Carr ({exc.reason}).") from None
        except ValueError:
            raise McMasterError("McMaster-Carr's answer could not be read.") from None

    def login(self) -> None:
        out = self._call("POST", "/v1/login", {"UserName": self.username, "Password": self.password}, auth=False)
        self.token = out.get("AuthToken", "")
        if not self.token:
            raise McMasterError("McMaster-Carr did not return a log-in token.")
        self.expires = time.time() + 23 * 3600          # tokens last 24 hours

    def logout(self) -> None:
        if self.token:
            try:
                self._call("POST", "/v1/logout")
            finally:
                self.token = ""

    # ---- products ---------------------------------------------------------------------------
    def product(self, part: str) -> dict:
        """Description, specifications and links of a part, subscribing to it if needed."""
        part = check_part_number(part)
        try:
            return self._call("GET", f"/v1/products/{urllib.parse.quote(part)}")
        except McMasterError as exc:
            if "not subscribed" not in str(exc).lower():
                raise
        return self._call("PUT", "/v1/products", {"URL": f"https://mcmaster.com/{part}"})

    def price(self, part: str) -> list:
        return self._call("GET", f"/v1/products/{urllib.parse.quote(check_part_number(part))}/price")

    def download_step(self, part: str, folder: str) -> tuple[str, dict]:
        """Download the part's 3-D STEP model into `folder` (kept as a cache): (path, product)."""
        info = self.product(part)
        links = {str(link.get("Key", "")): str(link.get("Value", "")) for link in info.get("Links", [])}
        step = next((v for k, v in links.items() if "STEP" in k.upper() and "3" in k), None)
        if not step:
            raise McMasterError(f"McMaster-Carr has no 3-D STEP model for {check_part_number(part)}.")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{check_part_number(part)}.step")
        if not (os.path.isfile(path) and os.path.getsize(path) > 0):
            data = self._call("GET", step if step.startswith("/v1/") else "/v1/cad/" + step.lstrip("/"), raw=True)
            if not data or b"ISO-10303" not in data[:200]:
                raise McMasterError("The file McMaster-Carr sent is not a STEP model.")
            tmp = path + ".part"
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
        return path, info


def describe(info: dict) -> str:
    """One plain line about a product: number, family, detail, status."""
    bits = [info.get("PartNumber", ""), info.get("FamilyDescription", ""), info.get("DetailDescription", "")]
    text = " - ".join(b for b in bits if b)
    if info.get("ProductStatus") and info["ProductStatus"] != "Active":
        text += f" ({info['ProductStatus']})"
    return text


def _plain(code: int, detail: dict) -> str:
    message = detail.get("ErrorMessage") or detail.get("ErrorDescription") or ""
    kind = str(detail.get("ErrorCode", ""))
    if code == 401:
        return ("McMaster-Carr refused the log-in: check the user name and password, and that the account is "
                "approved for the API." + (f" ({message})" if message else ""))
    if code == 403 and "NOT_SUBSCRIBED" in kind.upper() + message.upper().replace(" ", "_"):
        return "Not subscribed to this product."
    if code == 403:
        return "McMaster-Carr did not accept the request (log-in expired or not allowed)." + \
            (f" ({message})" if message else "")
    if code == 400:
        return "McMaster-Carr did not recognise that part number." + (f" ({message})" if message else "")
    if code == 429:
        return "McMaster-Carr is limiting downloads right now: try again later."
    return f"McMaster-Carr returned an error ({code})." + (f" ({message})" if message else "")


# ---- settings (user data folder, readable by this user only) ------------------------------
FIELDS = ("username", "cert_path", "remember", "password", "cert_password")


def settings_path() -> str:
    from forgecad.app_info import user_data_dir
    return str(user_data_dir() / "mcmaster.json")


def load_settings(path: str | None = None) -> dict:
    out = {"username": "", "cert_path": "", "remember": False, "password": "", "cert_password": ""}
    try:
        with open(path or settings_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            out.update({k: data[k] for k in FIELDS if k in data})
    except (OSError, ValueError):
        pass
    return out


def save_settings(values: dict, path: str | None = None) -> None:
    path = path or settings_path()
    keep = {k: values.get(k, "") for k in ("username", "cert_path")}
    keep["remember"] = bool(values.get("remember"))
    if keep["remember"]:                         # passwords only when asked, and never readable by others
        keep["password"], keep["cert_password"] = values.get("password", ""), values.get("cert_password", "")
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(keep, fh, indent=2)
    os.replace(tmp, path)
