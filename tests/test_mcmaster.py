# SPDX-License-Identifier: AGPL-3.0-or-later
"""McMaster-Carr parts by number, against a local stand-in for their API (no network)."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from forgecad.exchange import mcmaster as mc


@pytest.fixture
def server(occt_kernel, tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    from forgecad.document.session import Session
    s = Session(occt_kernel)
    sid = s.execute_dict({"command": "create_sketch", "plane": "XY"})["feature_id"]
    s.execute_dict({"command": "sketch_add_circle", "sketch_id": sid, "cx": 0.0, "cy": 0.0, "radius": 3.0})
    s.execute_dict({"command": "create_extrude", "sketch_id": sid, "distance": 20.0})
    step = tmp_path / "pin.step"
    assert s.export_step(str(step), "mm").ok
    state = {"subscribed": set(), "calls": [], "step": step.read_bytes()}
    info = {"PartNumber": "98381A475", "ProductStatus": "Active", "FamilyDescription": "Dowel Pin",
            "DetailDescription": "18-8 Stainless Steel, 6 mm Diameter, 20 mm Long",
            "Specifications": [{"Attribute": "Diameter", "Values": ["6 mm"]}],
            "Links": [{"Key": "Price", "Value": "/v1/products/98381A475/price"},
                      {"Key": "3-D STEP", "Value": "/v1/cad/98381A475_STEP.STEP"}]}

    class H(BaseHTTPRequestHandler):
        def _send(self, code, body=None, raw=None):
            data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authed(self):
            if self.headers.get("Authorization") != "Bearer tok123":
                self._send(403, {"ErrorCode": 403, "ErrorMessage": "EXPIRED_AUTHORIZATION_TOKEN"})
                return False
            return True

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            state["calls"].append(("POST", self.path))
            if self.path == "/v1/login":
                if body.get("Password") != "right":
                    return self._send(401, {"ErrorCode": 401, "ErrorMessage": "Incorrect credentials"})
                return self._send(200, {"AuthToken": "tok123", "ExpirationTS": "later"})
            return self._send(204)

        def do_PUT(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            state["calls"].append(("PUT", self.path))
            if not self._authed():
                return
            part = body["URL"].rsplit("/", 1)[-1]
            if part != "98381A475":
                return self._send(400, {"ErrorCode": 400, "ErrorMessage": "Invalid part number"})
            state["subscribed"].add(part)
            return self._send(201, info)

        def do_GET(self):
            state["calls"].append(("GET", self.path))
            if not self._authed():
                return
            if self.path == "/v1/products/98381A475":
                if "98381A475" not in state["subscribed"]:
                    return self._send(403, {"ErrorCode": 403, "ErrorMessage": "NOT_SUBSCRIBED_TO_PRODUCT"})
                return self._send(200, info)
            if self.path.startswith("/v1/cad/"):
                return self._send(200, raw=state["step"])
            return self._send(400, {"ErrorCode": 400})

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state["base"] = f"http://127.0.0.1:{srv.server_port}"
    yield state
    srv.shutdown()
    srv.server_close()


def test_part_by_number_subscribes_downloads_and_caches(server, tmp_path):
    client = mc.McMasterClient("me", "right", base=server["base"])
    path, info = client.download_step("98381a475", str(tmp_path / "cache"))
    assert os.path.basename(path) == "98381A475.step" and info["FamilyDescription"] == "Dowel Pin"
    assert ("PUT", "/v1/products") in server["calls"]               # subscribed when it was not
    n = len(server["calls"])
    client.download_step("98381A475", str(tmp_path / "cache"))      # cached: no second download
    assert not any(c[1].startswith("/v1/cad/") for c in server["calls"][n:])
    assert "Dowel Pin" in mc.describe(info)
    with pytest.raises(mc.McMasterError, match="did not recognise"):
        client.download_step("12345A678", str(tmp_path / "cache"))
    with pytest.raises(mc.McMasterError, match="refused the log-in"):
        mc.McMasterClient("me", "wrong", base=server["base"]).product("98381A475")
    with pytest.raises(mc.McMasterError, match="does not look like"):
        mc.check_part_number("hello world")


def test_client_certificate_pfx_and_settings(tmp_path):
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, pkcs12
    from cryptography.x509.oid import NameOID
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test customer")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    pfx = tmp_path / "me.pfx"
    pfx.write_bytes(pkcs12.serialize_key_and_certificates(b"me", key, cert, None, BestAvailableEncryption(b"pw")))
    assert mc.ssl_context(str(pfx), "pw") is not None
    with pytest.raises(mc.McMasterError, match="password is wrong"):
        mc.ssl_context(str(pfx), "nope")
    with pytest.raises(mc.McMasterError, match="not found"):
        mc.ssl_context(str(tmp_path / "missing.pfx"), "pw")
    path = str(tmp_path / "mcmaster.json")
    mc.save_settings({"username": "me", "cert_path": str(pfx), "password": "x", "cert_password": "y"}, path)
    assert mc.load_settings(path)["password"] == ""                # not remembered unless asked
    mc.save_settings({"username": "me", "password": "x", "remember": True}, path)
    assert mc.load_settings(path)["password"] == "x"
    if os.name == "posix":
        assert os.stat(path).st_mode & 0o077 == 0


def test_mcmaster_part_from_the_window_on_occt(server, occt_kernel, tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from forgecad.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(a[2]))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "state"))
    win = MainWindow(occt_kernel, use_3d_viewport=False, shortcuts_path=str(tmp_path / "s.json"),
                     claude_settings=str(tmp_path / "c.json"))
    said = []
    monkeypatch.setattr(win, "_say", said.append)
    win.mcmaster_settings_file = str(tmp_path / "mcmaster.json")
    assert win.mcmaster_part("98381A475") is None and "Tools > McMaster-Carr Settings" in said[-1]
    mc.save_settings({"username": "me", "password": "right", "remember": True}, win.mcmaster_settings_file)
    win.mcmaster_client_factory = lambda v: mc.McMasterClient(v["username"], v["password"], base=server["base"])
    fid = win.mcmaster_part("98381A475")
    f = win.session.document.find(fid)
    assert f.name.startswith("McMaster 98381A475")
    assert occt_kernel.signature(f.result).bbox[5] == pytest.approx(20.0)
    assert any("Dowel Pin" in line for line in said) and any("Diameter: 6 mm" in line for line in said)
    win.session.document.dirty = False
    win.close()
