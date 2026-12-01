"""HTTP transport with public-only DNS validation and pinned connections.

No proxy environment variables are used. Every redirect is revalidated.
"""
import http.client
import ipaddress
import io
import re
import shutil
import subprocess
import tempfile
import socket
import ssl
import time
import zlib
import certifi
from dataclasses import dataclass
from urllib.parse import quote, urljoin, urlsplit, urlunsplit


# Keep conservative exclusions explicit across supported Python versions;
# ipaddress's special-purpose registry changes between Python releases.
BLOCKED_V4 = tuple(ipaddress.ip_network(cidr) for cidr in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24", "192.168.0.0/16", "198.18.0.0/15",
    "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4"))
BLOCKED_V6 = tuple(ipaddress.ip_network(cidr) for cidr in (
    "2001::/23", "2001:db8::/32", "2002::/16", "3fff::/20"))


class FetchError(ValueError):
    pass


class HTTPStatusError(FetchError):
    def __init__(self, status, headers):
        self.status = status
        self.challenge = headers.get("cf-mitigated", "").lower() == "challenge"
        message = "HTTP {}".format(status)
        if self.challenge:
            message += ": Cloudflare browser verification required. This site is blocking automated copying. Ask the site owner to permit the crawler or provide a static export."
        elif status == 403:
            message += ": Access denied by the website. Ask the site owner to permit archiving; this page may require permission or a login."
        elif status == 401:
            message += ": Login required. This version does not copy authenticated pages."
        super().__init__(message)


def reject_challenge(response):
    # A challenge is not the requested resource, even if it has a 2xx status.
    if response.headers.get("cf-mitigated", "").lower() == "challenge":
        raise HTTPStatusError(response.status, response.headers)


def normalize(url, base=None):
    url = urljoin(base, url.strip()) if base else url.strip()
    if any(ord(c) < 32 or ord(c) == 127 for c in url) or "\\" in url:
        raise FetchError("Invalid URL characters")
    try:
        p = urlsplit(url)
        if p.scheme.lower() not in ("http", "https") or not p.hostname:
            raise FetchError("Only HTTP and HTTPS URLs are supported")
        if p.username is not None or p.password is not None:
            raise FetchError("URL credentials are not allowed")
        host = p.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        port = p.port
    except (ValueError, UnicodeError) as exc:
        raise FetchError(str(exc)) from exc
    if port not in (None, 80, 443):
        raise FetchError("Only ports 80 and 443 are allowed")
    authority = "[{}]".format(host) if ":" in host else host
    if port and port != (443 if p.scheme.lower() == "https" else 80):
        authority += ":{}".format(port)
    # Keep query ordering and encoding: changing them can alter server behavior.
    return urlunsplit((p.scheme.lower(), authority, quote(p.path or "/", safe="/%:@!$&'()*+,;=-._~"), quote(p.query, safe="%:@!$&'()*+,;=/?-._~"), ""))


def public_addresses(host, port):
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise FetchError("Local network hosts are blocked")
    try:
        answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise FetchError("DNS lookup failed: {}".format(exc)) from exc
    addresses = list(dict.fromkeys(item[4][0] for item in answers))
    if not addresses:
        raise FetchError("Host has no addresses")
    for address in addresses:
        ip = ipaddress.ip_address(address)
        # Explicit IPv6 transition checks prevent tunneling into private IPv4.
        if not ip.is_global or ip.is_multicast or ip.is_unspecified:
            raise FetchError("Non-public network address blocked")
        if isinstance(ip, ipaddress.IPv4Address) and any(ip in network for network in BLOCKED_V4):
            raise FetchError("Special-purpose network address blocked")
        if isinstance(ip, ipaddress.IPv6Address):
            if ip not in ipaddress.ip_network("2000::/3") or any(ip in network for network in BLOCKED_V6):
                raise FetchError("Non-public or special-purpose IPv6 address blocked")
            if ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip in ipaddress.ip_network("64:ff9b::/96"):
                raise FetchError("IPv6 transition addresses are blocked")
    return addresses


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, port, address, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context(cafile=certifi.where()))
        # A supplied SSLContext does not automatically advertise HTTP/1.1.
        if ssl.HAS_ALPN:
            self._context.set_alpn_protocols(["http/1.1"])
        self.address = address

    def connect(self):
        self.sock = socket.create_connection((self.address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)


@dataclass
class Response:
    url: str
    status: int
    headers: dict
    body: bytes

    @property
    def content_type(self):
        return self.headers.get("content-type", "").split(";", 1)[0].lower()

    def text(self):
        import re
        match = re.search(r"charset=[\"']?([^;\s\"']+)", self.headers.get("content-type", ""), re.I)
        try:
            return self.body.decode(match.group(1) if match else "utf-8", errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


def decode_body(body, headers, max_bytes):
    if len(body) > max_bytes:
        raise FetchError("Resource exceeds download size limit")
    encoding = headers.get("content-encoding", "").lower()
    if encoding in ("gzip", "deflate"):
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS if encoding == "gzip" else zlib.MAX_WBITS)
        body = dec.decompress(body, max_bytes + 1)
        if len(body) > max_bytes or dec.unconsumed_tail or not dec.eof:
            raise FetchError("Compressed resource exceeds limit or is incomplete")
    elif encoding not in ("", "identity"):
        raise FetchError("Unsupported content encoding")
    return body


class SafeClient:
    def __init__(self, user_agent, timeout=20, max_bytes=15 * 1024 * 1024, retries=2):
        self.user_agent = user_agent
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.retries = retries

    def get(self, url, before_request=None):
        url = normalize(url)
        for hop in range(11):
            if hop == 10:
                raise FetchError("Too many redirects")
            p = urlsplit(url)
            port = p.port or (443 if p.scheme == "https" else 80)
            response = None
            for attempt in range(self.retries + 1):
                # Re-resolve and validate ALL records on every connection; the
                # socket uses the checked IP, so DNS cannot change it afterward.
                addresses = public_addresses(p.hostname, port)
                if before_request:
                    before_request(url)
                conn = (PinnedHTTPS(p.hostname, port, addresses[attempt % len(addresses)], self.timeout)
                        if p.scheme == "https" else
                        http.client.HTTPConnection(addresses[attempt % len(addresses)], port, timeout=self.timeout))
                try:
                    target = urlunsplit(("", "", p.path or "/", p.query, ""))
                    conn.request("GET", target, headers={"Host": p.netloc, "User-Agent": self.user_agent,
                                                        "Accept-Encoding": "identity", "Connection": "close"})
                    raw = conn.getresponse()
                    headers = {k.lower(): v for k, v in raw.getheaders()}
                    body = raw.read(self.max_bytes + 1)
                    body = decode_body(body, headers, self.max_bytes)
                    response = Response(url, raw.status, headers, body)
                    reject_challenge(response)
                    if raw.status in (429, 500, 502, 503, 504) and attempt < self.retries:
                        time.sleep(min(2 ** attempt, 4))
                        continue
                    break
                except (OSError, http.client.HTTPException) as exc:
                    # Certificate errors are terminal. Never turn verification off
                    # or retry over plain HTTP to work around a TLS failure.
                    if isinstance(exc, ssl.SSLCertVerificationError):
                        raise FetchError("TLS certificate verification failed: {}".format(exc)) from exc
                    fallback_error = None
                    recoverable = isinstance(exc, (ssl.SSLError, socket.timeout,
                                                    ConnectionError, http.client.RemoteDisconnected))
                    curl = shutil.which("curl") if p.scheme == "https" and recoverable else None
                    if curl:
                        # Recheck DNS and robots/rate policy for this new connection.
                        checked = public_addresses(p.hostname, port)
                        if before_request:
                            before_request(url)
                        try:
                            response = self._curl_get(curl, url, checked[attempt % len(checked)])
                            reject_challenge(response)
                            if response.status in (429, 500, 502, 503, 504) and attempt < self.retries:
                                time.sleep(min(2 ** attempt, 4))
                                continue
                            break
                        except HTTPStatusError:
                            raise
                        except FetchError as fallback:
                            fallback_error = str(fallback)
                    if attempt == self.retries:
                        detail = "{}; curl fallback: {}".format(exc, fallback_error) if fallback_error else str(exc)
                        raise FetchError("Network request failed: {}".format(detail)) from exc
                    time.sleep(min(2 ** attempt, 4))
                finally:
                    conn.close()
            if response.status in (301, 302, 303, 307, 308):
                location = response.headers.get("location")
                if not location:
                    raise FetchError("Redirect has no Location")
                url = normalize(location, url)
                continue
            if not 200 <= response.status < 300:
                raise HTTPStatusError(response.status, response.headers)
            return response
        raise FetchError("Redirect limit exceeded")

    def _curl_get(self, executable, url, address):
        """One verified, pinned HTTPS hop; redirects return to get() for validation.

        Curl's TLS stack/HTTP2 support helps servers that close Python TLS or
        HTTP/1.1 connections. No shell, curlrc, proxy, cookie jar or redirect
        following is allowed. Read at most the configured byte limit into memory.
        """
        p = urlsplit(url)
        port = p.port or 443
        with tempfile.TemporaryDirectory(prefix="webcopy-http-") as directory:
            headers_path = directory + "/headers"
            command = [executable, "--disable", "--silent", "--show-error", "--globoff",
                       "--proxy", "", "--noproxy", "*", "--proto", "=https",
                       "--connect-timeout", str(self.timeout), "--max-time", str(self.timeout),
                       "--max-filesize", str(self.max_bytes), "--user-agent", self.user_agent,
                       "--header", "Accept-Encoding: identity", "--dump-header", headers_path]
            # Numeric IPv6 URLs already name the checked address. Domain names
            # and IPv4 URLs get an explicit DNS override, retaining TLS SNI.
            if ":" not in p.hostname:
                pinned = "[{}]".format(address) if ":" in address else address
                command.extend(["--resolve", "{}:{}:{}".format(p.hostname, port, pinned)])
            command.extend(["--url", url])
            with tempfile.TemporaryFile() as errors:
                try:
                    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
                except OSError as exc:
                    raise FetchError("Could not start curl: {}".format(exc)) from exc
                try:
                    body = process.stdout.read(self.max_bytes + 1)
                    if len(body) > self.max_bytes:
                        raise FetchError("Resource exceeds download size limit")
                    code = process.wait(timeout=self.timeout + 5)
                    if code:
                        errors.seek(0)
                        detail = errors.read(2000).decode("utf-8", errors="replace").strip()
                        raise FetchError(detail or "curl exited with code {}".format(code))
                except (OSError, subprocess.TimeoutExpired) as exc:
                    raise FetchError("curl transport failed: {}".format(exc)) from exc
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait()
                    process.stdout.close()
            with open(headers_path, "rb") as file:
                raw = file.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                raise FetchError("Response headers exceed size limit")
            blocks = [block for block in raw.split(b"\r\n\r\n") if block.startswith(b"HTTP/")]
            if not blocks:
                raise FetchError("curl returned no HTTP response headers")
            status_line, _, fields = blocks[-1].partition(b"\r\n")
            match = re.match(rb"HTTP/[^ ]+ ([0-9]{3})(?: |$)", status_line)
            if not match:
                raise FetchError("curl returned invalid HTTP status")
            headers = {key.lower(): value for key, value in http.client.parse_headers(io.BytesIO(fields + b"\r\n\r\n")).items()}
            return Response(url, int(match.group(1)), headers, decode_body(body, headers, self.max_bytes))
