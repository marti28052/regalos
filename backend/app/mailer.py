"""Envio de mails.

Configuracion por entorno:
  SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD,
  SMTP_SECURITY: starttls (por defecto) | ssl | none
  MAIL_FROM: remitente, ej "Concedido <avisos@concedido.com.ar>"
  MAIL_BACKEND: smtp (por defecto) | memory (tests) | log (solo escribe en el log)

Si no hay SMTP_HOST, los mails solo se escriben en el log (no se pierde nada
importante: la app funciona igual, solo no manda mails).
"""
import html
import logging
import os
import smtplib
import ssl
import threading
from email.message import EmailMessage
from email.utils import make_msgid

log = logging.getLogger("mailer")

SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587") or 587)
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_SECURITY = os.getenv("SMTP_SECURITY", "starttls").lower()
MAIL_FROM = os.getenv("MAIL_FROM", "Concedido <no-reply@localhost>")
MAIL_BACKEND = os.getenv("MAIL_BACKEND", "smtp" if SMTP_HOST else "log").lower()
BRAND = "Concedido"

OUTBOX: list[EmailMessage] = []  # MAIL_BACKEND=memory (tests)


def enabled() -> bool:
    return MAIL_BACKEND in ("smtp", "memory")


def _render_html(title: str, paragraphs: list[str], button: tuple[str, str] | None, footer: str) -> str:
    body = "".join(f'<p style="margin:0 0 14px">{p}</p>' for p in paragraphs)
    btn = ""
    if button:
        label, url = button
        btn = (f'<p style="margin:22px 0"><a href="{html.escape(url)}" '
               'style="background:#c2410c;color:#ffffff;text-decoration:none;padding:12px 20px;'
               f'border-radius:8px;display:inline-block;font-weight:600">{html.escape(label)}</a></p>'
               f'<p style="margin:0 0 14px;color:#6b665e;font-size:13px">Si el bot\u00f3n no anda, copi\u00e1 este link:<br>'
               f'<span style="word-break:break-all">{html.escape(url)}</span></p>')
    return f"""<!DOCTYPE html><html lang="es"><body style="margin:0;background:#f6f4f0;font-family:Arial,Helvetica,sans-serif;color:#1f1d1a">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f6f4f0;padding:24px 0"><tr><td align="center">
<table role="presentation" width="560" cellpadding="0" cellspacing="0" style="max-width:560px;width:100%;background:#ffffff;border:1px solid #e4e0d8;border-radius:12px">
<tr><td style="padding:18px 24px;border-bottom:1px solid #e4e0d8"><span style="color:#c2410c;font-weight:700;font-size:18px">{BRAND}</span>
<span style="color:#6b665e;font-size:13px"> &middot; Tu deseo, mi regalo</span></td></tr>
<tr><td style="padding:24px"><h1 style="font-size:20px;margin:0 0 16px">{html.escape(title)}</h1>{body}{btn}</td></tr>
<tr><td style="padding:14px 24px;border-top:1px solid #e4e0d8;color:#6b665e;font-size:12px">{footer}</td></tr>
</table></td></tr></table></body></html>"""


def build(to: str, subject: str, title: str, paragraphs_text: list[str],
          button: tuple[str, str] | None = None, footer: str = "") -> EmailMessage:
    """paragraphs_text: texto plano (se escapa para el HTML)."""
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = MAIL_FROM
    msg["To"] = to
    domain = MAIL_FROM.rsplit("@", 1)[-1].rstrip(">").strip() or "localhost"
    msg["Message-ID"] = make_msgid(domain=domain)
    text = "\n\n".join(paragraphs_text)
    if button:
        text += f"\n\n{button[0]}: {button[1]}"
    footer = footer or "Recib\u00eds este mail porque ten\u00e9s una cuenta en Concedido."
    text += f"\n\n--\n{footer}"
    msg.set_content(text)
    msg.add_alternative(
        _render_html(title, [html.escape(p) for p in paragraphs_text], button, html.escape(footer)),
        subtype="html",
    )
    return msg


def _send_now(msg: EmailMessage) -> None:
    if MAIL_BACKEND == "memory":
        OUTBOX.append(msg)
        return
    if MAIL_BACKEND != "smtp":
        log.info("mail (no enviado, MAIL_BACKEND=%s) para=%s asunto=%s", MAIL_BACKEND, msg["To"], msg["Subject"])
        return
    ctx = ssl.create_default_context()
    if SMTP_SECURITY == "ssl":
        server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=20, context=ctx)
    else:
        server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20)
    try:
        if SMTP_SECURITY == "starttls":
            server.starttls(context=ctx)
        if SMTP_USER:
            server.login(SMTP_USER, SMTP_PASSWORD)
        server.send_message(msg)
        log.info("mail enviado para=%s asunto=%s", msg["To"], msg["Subject"])
    finally:
        try:
            server.quit()
        except Exception:
            pass


def send(msg: EmailMessage) -> bool:
    """Envia ya. Devuelve False si fallo (y lo deja en el log, sin romper el pedido)."""
    try:
        _send_now(msg)
        return True
    except Exception:
        log.exception("no se pudo enviar el mail para=%s asunto=%s", msg["To"], msg["Subject"])
        return False


def send_async(msg: EmailMessage) -> None:
    """Envia en segundo plano, asi el pedido HTTP no espera al servidor SMTP."""
    if MAIL_BACKEND == "memory":
        send(msg)
        return
    threading.Thread(target=send, args=(msg,), daemon=True).start()
