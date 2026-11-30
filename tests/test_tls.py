"""TLS trust: ISRG roots are always loaded on top of the system certificates.

Background: Python on Windows trusts the system stores ROOT and CA. A PC that has an
expired cross-signed ISRG certificate cached in CA, but not the matching self-signed
root, fails with "certificate has expired" although the server chain is valid.
The synthetic tests rebuild that chain shape with test keys (needs openssl >= 3.4
for -not_before; skipped otherwise)."""
import hashlib
import re
import shutil
import socket
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import uploader as U

X1_SHA256 = "96bcec06264976f37460779acf28c5a7cfe8a3c0aae11a8ffcee05c0bddf08c6"
X2_SHA256 = "69729b8e15a86efc177a57afb7171dfc64add28c2fca8cf1507e34453ccb1470"


def _ders(pem):
    blocks = re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", pem, re.S)
    return [ssl.PEM_cert_to_DER_cert(b) for b in blocks]


def test_roots_are_isrg_x1_and_x2():
    ders = _ders(U.ISRG_ROOTS_PEM)
    assert [hashlib.sha256(d).hexdigest() for d in ders] == [X1_SHA256, X2_SHA256]


def _https_handler(opener):
    hs = [h for h in opener.handlers if isinstance(h, U._DLHTTPSHandler)]
    assert len(hs) == 1
    return hs[0]


def test_opener_context_has_roots_and_checks_stay_on():
    ctx = _https_handler(U._opener)._context
    loaded = ctx.get_ca_certs(binary_form=True)
    for d in _ders(U.ISRG_ROOTS_PEM):
        assert d in loaded
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True


def test_context_without_system_store_still_has_roots(monkeypatch):
    def broken():
        raise ssl.SSLError("store broken")
    monkeypatch.setattr(U.ssl, "create_default_context", broken)
    ctx = U.tls_context()
    assert sorted(ctx.get_ca_certs(binary_form=True)) == sorted(_ders(U.ISRG_ROOTS_PEM))
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True


# --------------------------------------------------------------------------- #
# synthetic chain like midasmarket.app (Nov 2026):
#   leaf <- YE2 <- Root YE (cross by X2) <- ISRG Root X2 (cross by X1, new) [<- X1]
# --------------------------------------------------------------------------- #
def _openssl():
    cands = [shutil.which("openssl"),
             r"C:\Program Files\Git\mingw64\bin\openssl.exe",
             r"C:\Program Files\Git\usr\bin\openssl.exe"]
    for c in cands:
        if not c or not Path(c).is_file():
            continue
        try:
            out = subprocess.run([c, "version"], capture_output=True, text=True, timeout=20).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        m = re.match(r"OpenSSL (\d+)\.(\d+)", out)
        if m and (int(m.group(1)), int(m.group(2))) >= (3, 4):
            return c
    return None


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    exe = _openssl()
    if not exe:
        pytest.skip("openssl >= 3.4 not found")
    d = tmp_path_factory.mktemp("pki")

    def run(*args):
        subprocess.run([exe, *args], cwd=d, check=True, capture_output=True, timeout=60)

    (d / "ca.ext").write_text("basicConstraints=critical,CA:TRUE\n"
                              "keyUsage=critical,keyCertSign,cRLSign\n"
                              "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n")
    (d / "leaf.ext").write_text("basicConstraints=critical,CA:FALSE\n"
                                "keyUsage=critical,digitalSignature\n"
                                "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n"
                                "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n")
    for k in ("x1", "x2", "ye", "ye2", "leaf", "dst"):
        run("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", f"{k}.key")

    def cert(out, key, subj, nb, na, ca=None, ext="ca.ext"):
        run("req", "-new", "-key", f"{key}.key", "-subj", subj, "-out", f"{out}.csr")
        sign = ["-CA", f"{ca[0]}.pem", "-CAkey", f"{ca[1]}.key"] if ca else ["-key", f"{key}.key"]
        run("x509", "-req", "-in", f"{out}.csr", *sign, "-not_before", nb, "-not_after", na,
            "-extfile", ext, "-out", f"{out}.pem")

    cert("x1", "x1", "/O=ISRG/CN=ISRG Root X1", "20150604000000Z", "20990604000000Z")
    cert("x2", "x2", "/O=ISRG/CN=ISRG Root X2", "20200904000000Z", "20990917000000Z")
    cert("x2_old", "x2", "/O=ISRG/CN=ISRG Root X2", "20200904000000Z", "20250915000000Z", ("x1", "x1"))
    cert("x2_new", "x2", "/O=ISRG/CN=ISRG Root X2", "20260513000000Z", "20990902000000Z", ("x1", "x1"))
    cert("ye", "ye", "/O=ISRG/CN=Root YE", "20260513000000Z", "20990902000000Z", ("x2", "x2"))
    cert("ye2", "ye2", "/O=ISRG/CN=YE2", "20250903000000Z", "20990902000000Z", ("ye", "ye"))
    cert("leaf", "leaf", "/CN=localhost", "20261113000000Z", "20990211000000Z", ("ye2", "ye2"),
         ext="leaf.ext")
    cert("dst", "dst", "/O=DST/CN=DST Root CA X3", "20000930000000Z", "20210930000000Z")
    cert("x1_dst", "x1", "/O=ISRG/CN=ISRG Root X1", "20210120000000Z", "20240930000000Z", ("dst", "dst"))
    chain = "".join((d / f"{n}.pem").read_text() for n in ("leaf", "ye2", "ye", "x2_new"))
    (d / "chain.pem").write_text(chain)
    return d


@pytest.fixture(scope="module")
def tls_server(pki):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(pki / "chain.pem", pki / "leaf.key")

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    class S(ThreadingHTTPServer):
        def get_request(self):
            sock, addr = super().get_request()
            sock.settimeout(10)                 # a stuck client cannot block the server
            return ctx.wrap_socket(sock, server_side=True), addr

        def handle_error(self, request, client_address):
            pass                                # failed handshakes are expected here

    srv = S(("127.0.0.1", 0), H)
    srv.socket.settimeout(None)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def _store(pki, *names):
    """A client context that only knows `names` - like a Windows store."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if names:
        ctx.load_verify_locations(cadata="".join((pki / f"{n}.pem").read_text() for n in names))
    return ctx


def _handshake(ctx, port):
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        with ctx.wrap_socket(s, server_hostname="localhost"):
            return True


def _roots(pki):
    return (pki / "x1.pem").read_text() + (pki / "x2.pem").read_text()


@pytest.mark.parametrize("store", [("x1", "x2_old"), ("dst", "x1_dst")],
                         ids=["cached-x2-cross-2025", "cached-dst-chain-2024"])
def test_expired_cached_cross_breaks_plain_store(pki, tls_server, store):
    with pytest.raises(ssl.SSLCertVerificationError) as e:
        _handshake(_store(pki, *store), tls_server)
    assert "expired" in str(e.value)


@pytest.mark.parametrize("store", [("x1", "x2_old"), ("dst", "x1_dst")],
                         ids=["cached-x2-cross-2025", "cached-dst-chain-2024"])
def test_roots_on_top_fix_expired_cached_cross(pki, tls_server, store):
    ctx = U.tls_context(roots=_roots(pki), base=_store(pki, *store))
    assert _handshake(ctx, tls_server)


def test_wrong_host_still_rejected(pki, tls_server):
    ctx = U.tls_context(roots=_roots(pki), base=_store(pki))
    with socket.create_connection(("127.0.0.1", tls_server), timeout=10) as s:
        with pytest.raises(ssl.SSLCertVerificationError) as e:
            ctx.wrap_socket(s, server_hostname="midasmarket.app")
    assert "mismatch" in str(e.value).lower()


def test_handler_passes_context_to_requests(pki, tls_server, monkeypatch):
    real = U.tls_context
    monkeypatch.setattr(U, "tls_context",
                        lambda: real(roots=_roots(pki), base=_store(pki, "x1", "x2_old")))
    opener = U.urllib.request.build_opener(U._NoRedirect, U._DLHTTPSHandler)
    with opener.open(f"https://127.0.0.1:{tls_server}/", timeout=10) as r:
        assert r.status == 200 and r.read() == b"ok"
