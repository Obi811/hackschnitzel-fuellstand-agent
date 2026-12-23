"""Hilfen für den Einrichtungsassistenten: Kamera-Diagnose und ONVIF-Suche.

Diagnose: prüft NUR die eine eingetragene Adresse (Namensauflösung, RTSP-/HTTP-Port, RTSP-DESCRIBE mit
Anmeldung, Bildabruf) und übersetzt das Ergebnis in eine verständliche Meldung. Kein Portscan.

Suche: ONVIF WS-Discovery – eine einzelne Multicast-Anfrage (239.255.255.250:3702); Kameras melden
sich selbst. Es werden keine Adressen oder Ports durchprobiert.
"""
from __future__ import annotations

import hashlib
import os
import re
import socket
import time
import uuid
from urllib.parse import unquote, urlsplit

from .sources import CaptureError, RtspSource, build_rtsp_url

# ---- Diagnose ---------------------------------------------------------------


class _CamView:
    """Minimaler Config-Ersatz, damit RtspSource mit ungespeicherten Testwerten arbeiten kann."""

    def __init__(self, cam: dict):
        self.cam = cam

    def section(self, name: str) -> dict:
        return dict(self.cam) if name == "camera" else {}


def tcp_probe(host: str, port: int, timeout: float = 3.0) -> str:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return "open"
    except ConnectionRefusedError:
        return "refused"
    except (socket.timeout, TimeoutError):
        return "timeout"
    except OSError:
        return "error"


def _read_response(sock: socket.socket) -> tuple[int | None, list[tuple[str, str]]]:
    buf = b""
    while b"\r\n\r\n" not in buf and len(buf) < 16384:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    head = buf.split(b"\r\n\r\n", 1)[0].decode("latin-1", errors="replace").split("\r\n")
    m = re.match(r"RTSP/\d\.\d\s+(\d{3})", head[0] if head else "")
    headers = [(k.strip().lower(), v.strip()) for k, _, v in (h.partition(":") for h in head[1:]) if k]
    return (int(m.group(1)) if m else None), headers


def _auth_header(challenges: list[str], user: str, pw: str, uri: str) -> str | None:
    digest = next((c for c in challenges if c.lower().startswith("digest")), None)
    if digest:
        p = dict(re.findall(r'(\w+)="?([^",]*)"?', digest[6:]))
        ha1 = hashlib.md5(f"{user}:{p.get('realm', '')}:{pw}".encode()).hexdigest()
        ha2 = hashlib.md5(f"DESCRIBE:{uri}".encode()).hexdigest()
        nonce = p.get("nonce", "")
        fields = f'username="{user}", realm="{p.get("realm", "")}", nonce="{nonce}", uri="{uri}"'
        if "auth" in p.get("qop", "").split(","):
            cnonce = os.urandom(8).hex()
            resp = hashlib.md5(f"{ha1}:{nonce}:00000001:{cnonce}:auth:{ha2}".encode()).hexdigest()
            fields += f', qop=auth, nc=00000001, cnonce="{cnonce}"'
        else:
            resp = hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode()).hexdigest()
        return f'Digest {fields}, response="{resp}"'
    if any(c.lower().startswith("basic") for c in challenges):
        import base64
        return "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()
    return None


def rtsp_describe(host: str, port: int, uri: str, user: str, pw: str, timeout: float = 4.0) -> int | None:
    """RTSP-DESCRIBE (mit Digest/Basic-Anmeldung). Liefert den Statuscode, z. B. 200, 401, 404."""
    def send(sock, cseq, extra=""):
        sock.sendall((f"DESCRIBE {uri} RTSP/1.0\r\nCSeq: {cseq}\r\nAccept: application/sdp\r\n"
                      f"User-Agent: fuellstand-agent\r\n{extra}\r\n").encode())
        return _read_response(sock)

    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        status, headers = send(sock, 1)
        if status != 401 or not user:
            return status
        auth = _auth_header([v for k, v in headers if k == "www-authenticate"], user, pw, uri)
        if not auth:
            return status
        try:
            status, _ = send(sock, 2, f"Authorization: {auth}\r\n")
        except OSError:  # manche Kameras schließen nach 401 die Verbindung
            with socket.create_connection((host, port), timeout=timeout) as s2:
                s2.settimeout(timeout)
                status, _ = send(s2, 2, f"Authorization: {auth}\r\n")
        return status


def _split_hostport(value: str, default_port: int) -> tuple[str, int]:
    u = urlsplit("//" + value.strip())
    return (u.hostname or ""), (u.port or default_port)


def diagnose(cam: dict, probe_timeout: float = 3.0) -> dict:
    """Kamera mit den übergebenen (ungespeicherten) Werten testen.

    Rückgabe: ok, code (ok|config|dns|unreachable|rtsp_off|auth|path|stream|http), message, via (rtsp|http),
    image (numpy-Array oder None). Meldungen enthalten nie Passwörter.
    """
    res = {"ok": False, "code": "", "message": "", "via": None, "image": None, "warning": ""}
    rtsp_url = (cam.get("rtsp_url") or "").strip()
    http_host_val = (cam.get("http_host") or "").strip()
    if not rtsp_url and not http_host_val:
        return res | {"code": "config", "message": "Bitte die IP-Adresse oder den Hostnamen der Kamera eintragen."}

    host, port, uri = "", 554, ""
    if rtsp_url:
        try:
            u = urlsplit(build_rtsp_url(cam))
            host, port = u.hostname or "", u.port or 554
        except (CaptureError, ValueError):
            host = ""
        if not host:
            return res | {"code": "config", "message": "Die RTSP-URL ist ungültig (Format: rtsp://HOST:554/Pfad)."}
        uri = f"rtsp://{u.netloc.rsplit('@', 1)[-1]}{u.path or '/'}" + (f"?{u.query}" if u.query else "")
    https = bool(cam.get("http_https"))
    hhost, hport = _split_hostport(http_host_val or host, 443 if https else 80)

    try:
        socket.getaddrinfo(host or hhost, None)
    except (socket.gaierror, UnicodeError):
        return res | {"code": "dns", "message": f"Der Name „{host or hhost}“ lässt sich nicht auflösen. "
                                                "Bitte die IP-Adresse der Kamera eintragen (steht in der Reolink-App "
                                                "unter Geräteinfo bzw. in der Fritzbox/im Router)."}

    rtsp_msg = ""
    http_state = None
    if rtsp_url:
        state = tcp_probe(host, port, probe_timeout)
        if state == "open":
            try:
                status = rtsp_describe(host, port, uri, str(cam.get("username") or ""), str(cam.get("password") or ""),
                                       probe_timeout + 1)
            except OSError:
                status = None
            if status == 401:
                res.update(code="auth", message="Die Kamera lehnt Benutzer oder Passwort ab. Bitte die Zugangsdaten "
                                                "prüfen (dieselben wie in der Reolink-App).")
            elif status == 404:
                res.update(code="path", message="Die Kamera ist erreichbar, kennt diesen Stream aber nicht. "
                                                "Bitte Kanal, Stream oder Codec (H.264/H.265) prüfen.")
            else:
                try:
                    view = dict(cam, retries=0, http_fallback=False)
                    res.update(image=RtspSource(_CamView(view)).grab(), via="rtsp", ok=True, code="ok",
                               message="Kamera verbunden – Bild per RTSP empfangen.")
                    return res
                except CaptureError as exc:
                    res.update(code="stream", message=f"RTSP-Port erreichbar, aber kein Bild empfangen ({exc}).")
            rtsp_msg = res["message"]
        else:
            http_state = tcp_probe(hhost, hport, probe_timeout)
            if state == "refused" or http_state == "open":
                res.update(code="rtsp_off", message=f"Die Kamera antwortet, aber der RTSP-Port {port} ist "
                           "geschlossen. Bitte RTSP aktivieren (Reolink-App/Web: Einstellungen → Netzwerk → "
                           "Erweitert → Porteinstellungen → RTSP) oder den Port prüfen.")
            else:
                return res | {"code": "unreachable", "message": f"Die Kamera unter {host} ist nicht erreichbar "
                              "(keine Antwort). Bitte IP-Adresse, Netzwerkkabel/WLAN und Stromversorgung prüfen."}
            rtsp_msg = res["message"]

    # HTTP-Snapshot als Ersatz bzw. einzige Quelle
    if cam.get("http_fallback") or not rtsp_url or res["code"] == "rtsp_off":
        if http_state is None:
            http_state = tcp_probe(hhost, hport, probe_timeout)
        if http_state != "open":
            if not rtsp_url:
                return res | {"code": "unreachable", "message": f"Die Kamera unter {hhost}:{hport} ist nicht erreichbar."}
            return res
        try:
            img = RtspSource(_CamView(cam))._grab_http(dict(cam, http_host=http_host_val or f"{hhost}:{hport}"))
        except CaptureError as exc:
            if "Anmeldung" in str(exc):
                return res | {"code": "auth", "message": "Die Kamera lehnt Benutzer oder Passwort ab (HTTP-Snapshot). "
                                                         "Bitte die Zugangsdaten prüfen."}
            if not res["code"]:
                res.update(code="http", message=str(exc))
            return res
        res.update(image=img, via="http", ok=True,
                   message="Kamera verbunden – Bild per HTTP-Snapshot empfangen.")
        if rtsp_msg:
            res["warning"] = rtsp_msg + " Der Agent nutzt bis dahin den HTTP-Snapshot."
            res["code"] = "ok_http"
        else:
            res["code"] = "ok"
    return res


# ---- ONVIF WS-Discovery -------------------------------------------------------
WSD_ADDR = ("239.255.255.250", 3702)
PROBE_TEMPLATE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
    'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
    'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
    'xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
    '<e:Header><w:MessageID>uuid:{id}</w:MessageID>'
    '<w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
    '<w:Action e:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>'
    '</e:Header><e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>'
)


def _tag(xml: str, name: str) -> str:
    m = re.search(rf"<(?:[\w-]+:)?{name}(?:\s[^>]*)?>(.*?)</(?:[\w-]+:)?{name}>", xml, re.S)
    return m.group(1).strip() if m else ""


def parse_probe_match(data: bytes, sender_ip: str = "") -> dict | None:
    """Antwort (ProbeMatches) auswerten – per Regex, ohne XML-Entitäten aufzulösen."""
    xml = data[:65536].decode("utf-8", errors="replace")
    if "ProbeMatch" not in xml:
        return None
    xaddrs = _tag(xml, "XAddrs").split()
    scopes = _tag(xml, "Scopes").split()

    def scope(kind):
        vals = [unquote(s.rsplit("/", 1)[-1]) for s in scopes if f"onvif.org/{kind}/" in s]
        return " ".join(vals)[:80]

    ip = ""
    for xa in xaddrs:
        h = urlsplit(xa).hostname or ""
        if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", h):
            ip = h
            break
    ip = ip or sender_ip
    if not ip:
        return None
    name, hw = scope("name"), scope("hardware")
    return {"ip": ip, "name": name, "hardware": hw, "xaddrs": xaddrs[:3],
            "reolink": "reolink" in (name + hw + xml[:4000]).lower()}


def discover(timeout: float = 3.0) -> list[dict]:
    """ONVIF-Kameras im lokalen Netz per WS-Discovery-Multicast finden."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    found: dict[str, dict] = {}
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)  # nur lokales Netz
        sock.settimeout(0.5)
        sock.sendto(PROBE_TEMPLATE.format(id=uuid.uuid4()).encode(), WSD_ADDR)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data, addr = sock.recvfrom(65536)
            except socket.timeout:
                continue
            m = parse_probe_match(data, addr[0])
            if m and m["ip"] not in found:
                found[m["ip"]] = m
    finally:
        sock.close()
    return sorted(found.values(), key=lambda d: (not d["reolink"], d["ip"]))
