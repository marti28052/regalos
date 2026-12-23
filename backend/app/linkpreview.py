"""Vista previa de links: baja una pagina de producto y extrae titulo, foto y precio.

Seguridad (el servidor hace pedidos a URLs que manda el usuario -> riesgo SSRF):
  - solo http/https, puertos 80/443/8080/8443, sin usuario:clave en la URL
  - el host se resuelve y TODAS sus IPs tienen que ser publicas (nada de 127.x,
    10.x, 192.168.x, 169.254.x, IPv6 locales, etc.)
  - la conexion va a la IP ya validada (no se vuelve a resolver: evita DNS rebinding);
    el nombre se manda en Host y en SNI, y el certificado se valida contra el nombre
  - cada redireccion se valida igual (maximo 5)
  - limites de tiempo y de tamanio, sin proxies del entorno
"""
import asyncio
import ipaddress
import json
import os
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

ALLOW_PRIVATE = os.getenv("LINK_PREVIEW_ALLOW_PRIVATE") == "1"  # solo para tests
ALLOWED_PORTS = {80, 443, 8080, 8443}
MAX_HTML_BYTES = 2_000_000
MAX_REDIRECTS = 5
TIMEOUT = httpx.Timeout(8.0, connect=5.0)
USER_AGENT = "Mozilla/5.0 (compatible; ConcedidoBot/1.0; vista previa de links)"
VERIFY: object = True  # los tests lo reemplazan por un SSLContext propio


class FetchError(Exception):
    pass


# ---------- red ----------

def check_ip(ip: str) -> None:
    addr = ipaddress.ip_address(ip)
    if ALLOW_PRIVATE:
        return
    if addr.version == 6 and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if not addr.is_global or addr.is_multicast:
        raise FetchError("Ese link apunta a una direccion no permitida")


async def resolve(host: str, port: int) -> str:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise FetchError("No se encontro el sitio")
    ips = list(dict.fromkeys(info[4][0] for info in infos))
    if not ips:
        raise FetchError("No se encontro el sitio")
    for ip in ips:
        check_ip(ip)
    return ips[0]


async def fetch(url: str, max_bytes: int, accept: str, truncate: bool = False) -> tuple[str, str, bytes, str | None]:
    """Devuelve (url_final, content_type, cuerpo, encoding)."""
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise FetchError("El link tiene que empezar con http:// o https://")
        if parts.username or parts.password:
            raise FetchError("Link no permitido")
        https = parts.scheme == "https"
        port = parts.port or (443 if https else 80)
        if port not in ALLOWED_PORTS:
            raise FetchError("Puerto no permitido")
        host = parts.hostname

        ip = await resolve(host, port)
        ip_netloc = f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"
        target = parts._replace(netloc=ip_netloc, fragment="").geturl()
        host_header = host if parts.port is None else f"{host}:{port}"
        headers = {
            "Host": host_header,
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Language": "es-AR,es;q=0.9,en;q=0.5",
        }
        extensions = {"sni_hostname": host} if https else {}

        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, verify=VERIFY, trust_env=False) as client:
                async with client.stream("GET", target, headers=headers, extensions=extensions) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location")
                        if not location:
                            raise FetchError("Redireccion invalida")
                        url = urljoin(url, location)
                        continue
                    if resp.status_code >= 400:
                        raise FetchError(f"El sitio respondio con error {resp.status_code}")
                    buf = bytearray()
                    async for chunk in resp.aiter_bytes():
                        buf += chunk
                        if len(buf) > max_bytes:
                            if truncate:
                                del buf[max_bytes:]
                                break
                            raise FetchError("El archivo es demasiado grande")
                    return url, resp.headers.get("content-type", ""), bytes(buf), resp.charset_encoding
        except httpx.TimeoutException:
            raise FetchError("El sitio tardo demasiado en responder")
        except httpx.HTTPError:
            raise FetchError("No se pudo conectar con el sitio")
    raise FetchError("Demasiadas redirecciones")


# ---------- parseo ----------

class _MetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title = ""
        self.ld_json: list[str] = []
        self.image_src: str | None = None
        self._in_title = False
        self._in_ld = False
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta" or "itemprop" in a:
            key = (a.get("property") or a.get("name") or a.get("itemprop") or "").strip().lower()
            content = a.get("content", "").strip()
            if key and content and key not in self.meta:
                self.meta[key] = content
        if tag == "link" and a.get("rel", "").lower() == "image_src" and a.get("href"):
            self.image_src = a["href"]
        elif tag == "title" and not self.title:
            self._in_title, self._buf = True, []
        elif tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self._in_ld, self._buf = True, []

    def handle_endtag(self, tag):
        if tag == "title" and self._in_title:
            self.title = "".join(self._buf).strip()
            self._in_title = False
        elif tag == "script" and self._in_ld:
            self.ld_json.append("".join(self._buf))
            self._in_ld = False

    def handle_data(self, data):
        if self._in_title or self._in_ld:
            self._buf.append(data)


def _iter_ld(node):
    if isinstance(node, list):
        for x in node:
            yield from _iter_ld(x)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "mainEntity", "itemListElement"):
            if key in node:
                yield from _iter_ld(node[key])


def _is_product(d: dict) -> bool:
    t = d.get("@type")
    types = t if isinstance(t, list) else [t]
    return any(str(x).lower() in ("product", "productgroup") for x in types)


def _ld_image(img):
    if isinstance(img, str):
        return img
    if isinstance(img, list) and img:
        return _ld_image(img[0])
    if isinstance(img, dict):
        return img.get("url") or img.get("contentUrl")
    return None


def parse_price(value) -> float | None:
    """Acepta 30000, '30000.50', '30.000', '30.000,50', '$ 1.234.567', '1,234.56'."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 2) if value >= 0 else None
    s = re.sub(r"[^\d.,]", "", str(value))
    if not s or not re.search(r"\d", s):
        return None
    if "." in s and "," in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", "") if re.fullmatch(r"\d{1,3}(,\d{3})+", s) else s.replace(",", ".")
    elif "." in s and re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def _clean(text: str | None, limit: int) -> str | None:
    if not text:
        return None
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] if text else None


def parse_html(html: str, base_url: str) -> dict:
    p = _MetaParser()
    try:
        p.feed(html)
        p.close()
    except Exception:
        pass
    m = p.meta

    product: dict = {}
    for raw in p.ld_json:
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        for d in _iter_ld(data):
            if _is_product(d):
                product = d
                break
        if product:
            break

    offers = product.get("offers") if product else None
    if isinstance(offers, list):
        offers = offers[0] if offers else None
    offers = offers if isinstance(offers, dict) else {}

    title = (m.get("og:title") or m.get("twitter:title") or product.get("name") or p.title)
    description = (m.get("og:description") or m.get("description") or m.get("twitter:description")
                   or (product.get("description") if isinstance(product.get("description"), str) else None))
    image = (m.get("og:image:secure_url") or m.get("og:image") or m.get("og:image:url")
             or m.get("twitter:image") or m.get("twitter:image:src") or _ld_image(product.get("image"))
             or m.get("image") or p.image_src)
    price = (parse_price(m.get("product:price:amount")) or parse_price(m.get("og:price:amount"))
             or parse_price(offers.get("price")) or parse_price(offers.get("lowPrice"))
             or parse_price(m.get("price")))
    currency = (m.get("product:price:currency") or m.get("og:price:currency")
                or offers.get("priceCurrency") or m.get("pricecurrency"))
    site = m.get("og:site_name") or (urlsplit(base_url).hostname or "").removeprefix("www.")

    image_url = None
    if image:
        image_url = urljoin(base_url, image.strip())
        if not image_url.startswith(("http://", "https://")):
            image_url = None

    return {
        "url": base_url,
        "title": _clean(title, 200),
        "description": _clean(description, 300),
        "image_url": image_url,
        "price": price,
        "currency": _clean(currency, 8),
        "site": _clean(site, 100),
    }


async def preview(url: str) -> dict:
    final_url, ctype, body, encoding = await fetch(
        url, MAX_HTML_BYTES, "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5", truncate=True
    )
    # Algunos sitios mandan tipos raros (octet-stream, text/plain): se intenta igual.
    # Solo se rechaza lo que claramente no es una pagina.
    if ctype.lower().startswith(("image/", "video/", "audio/", "font/", "application/pdf", "application/zip")):
        raise FetchError("El link no es una pagina web")
    html = body.decode(encoding or "utf-8", errors="replace")
    result = parse_html(html, final_url)
    result["url"] = url
    return result


async def fetch_image(url: str, max_bytes: int) -> bytes:
    _, _, body, _ = await fetch(url, max_bytes, "image/avif,image/webp,image/*;q=0.9,*/*;q=0.5")
    return body
