"""Talking to mail servers directly: checking the IMAP or SMTP sign-in an admin entered, and sending a
reply over SMTP in the same conversation (In-Reply-To and References name the email answered, so the
customer's mail app threads it), or a new message over SMTP.

These calls block (imaplib, smtplib); the web app runs them in a worker thread. Connections are
always encrypted: IMAP over TLS (port 993), SMTP over TLS (465) or upgraded with STARTTLS (587).
"""

import imaplib
import re
import smtplib
import ssl
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from email.message import EmailMessage
from email.utils import formataddr, formatdate, getaddresses, make_msgid

TIMEOUT = 20
SECURITY = ("ssl", "starttls")
# A real Message-ID; emails without one were given "<date|subject>" by the collector, which answers nothing.
MESSAGE_ID = re.compile(r"<[^<>\s]+@[^<>\s]+>")
# One plain address: no list separators, quotes or comments that could name a second recipient. The
# domain is dot-separated labels and the pattern is anchored, so it has one way to match and stays
# linear on any input.
ADDRESS = re.compile(r'\A[^@\s<>,;:"()\[\]\\]+@[^@\s<>,;:"()\[\]\\.]+(?:\.[^@\s<>,;:"()\[\]\\.]+)+\Z')
SEPARATORS = re.compile(r",[\s,]*")  # a comma and any gaps and further commas after it (linear: starts at a comma only)
MAX_TYPED = 4000  # characters in one To, Cc or Bcc field
MAX_RECIPIENTS = 10  # addresses in one email, To, Cc and Bcc together
NOT_ASCII = "The sign-in or password has characters the mail server cannot take: mail servers expect plain ASCII."

# The classes used to connect; tests put stand-ins here.
IMAP = imaplib.IMAP4_SSL
SMTP_SSL = smtplib.SMTP_SSL
SMTP = smtplib.SMTP


class MailError(Exception):
    """A mail server refused, or could not be reached; the message is for people."""


@dataclass(frozen=True)
class Smtp:
    """How replies from one mailbox are sent. The password is kept apart (sealed, see vault.py)."""

    host: str
    port: int
    security: str  # one of SECURITY
    user: str
    from_address: str
    from_name: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def _why(error: Exception) -> str:
    text = error.args[-1] if error.args else error
    if isinstance(text, bytes):
        text = text.decode(errors="replace")
    return _one_line(text)[:200] or error.__class__.__name__


def check_imap(host: str, port: int, user: str, password: str) -> None:
    """Sign in and open INBOX read-only; MailError says what went wrong."""
    try:
        with IMAP(host, port, ssl_context=ssl.create_default_context(), timeout=TIMEOUT) as imap:
            imap.login(user, password)
            status, _ = imap.select("INBOX", readonly=True)
            if status != "OK":
                raise MailError("Signed in, but the mailbox has no INBOX folder.")
    except imaplib.IMAP4.error as error:
        raise MailError(f"The mail server refused the sign-in: {_why(error)}") from None
    except ssl.SSLError as error:
        raise MailError(f"No secure connection to {host}:{port} ({_why(error)}). IMAP needs TLS, usually port 993.") from None
    except UnicodeError:  # imaplib sends the sign-in as ASCII; say so without echoing any of it
        raise MailError(NOT_ASCII) from None
    except OSError as error:
        raise MailError(f"Could not reach {host}:{port} ({_why(error)}).") from None


def _open_smtp(smtp: Smtp, password: str) -> smtplib.SMTP:
    if smtp.security not in SECURITY:
        raise MailError("Choose SSL (usually port 465) or STARTTLS (usually port 587).")
    context = ssl.create_default_context()
    if smtp.security == "ssl":
        server = SMTP_SSL(smtp.host, smtp.port, timeout=TIMEOUT, context=context)
    else:
        server = SMTP(smtp.host, smtp.port, timeout=TIMEOUT)
        try:
            server.starttls(context=context)
        except BaseException:
            server.close()
            raise
    try:
        server.login(smtp.user, password)
    except BaseException:
        server.close()
        raise
    return server


def _smtp_errors(smtp: Smtp, action):
    try:
        return action()
    except smtplib.SMTPAuthenticationError as error:
        raise MailError(f"The SMTP server refused the sign-in: {_why(error)}") from None
    except smtplib.SMTPRecipientsRefused:
        raise MailError("The SMTP server refused the address this reply goes to.") from None
    except smtplib.SMTPNotSupportedError:
        raise MailError(f"{smtp.host} does not offer STARTTLS on port {smtp.port}: try SSL on port 465.") from None
    except smtplib.SMTPException as error:
        raise MailError(f"The SMTP server refused: {_why(error)}") from None
    except ssl.SSLError as error:
        raise MailError(f"No secure connection to {smtp.host}:{smtp.port} ({_why(error)}).") from None
    except UnicodeError:  # smtplib sends the sign-in as ASCII
        raise MailError(NOT_ASCII) from None
    except OSError as error:
        raise MailError(f"Could not reach {smtp.host}:{smtp.port} ({_why(error)}).") from None


def check_smtp(smtp: Smtp, password: str) -> None:
    """Sign in and leave; MailError says what went wrong."""

    def sign_in():
        _open_smtp(smtp, password).quit()

    _smtp_errors(smtp, sign_in)


def _people(people: Sequence[tuple[str, str]]) -> str:
    """A To or Cc header's value: each person as "Name <address>" (or the bare address), comma-separated."""
    return ", ".join(formataddr((_one_line(name), address)) for name, address in people)


def reply_message(
    smtp: Smtp, to_name: str, to_address: str, subject: str, message_id: str, text: str, cc: Sequence[tuple[str, str]] = (),
) -> EmailMessage:
    """The reply as it will leave: from the mailbox, to the sender (and `cc`, as (name, address)), "Re:"
    the subject, in the thread. Blind copies are never in the headers: send names them in the envelope only."""
    to_address = to_address.strip()
    if not ADDRESS.fullmatch(to_address):
        raise MailError("This email has no sender address to answer.")
    subject = _one_line(subject) or "(no subject)"
    message = EmailMessage()
    try:
        message["From"] = formataddr((_one_line(smtp.from_name), smtp.from_address))
        message["To"] = formataddr((_one_line(to_name), to_address))
        if cc:
            message["Cc"] = _people(cc)
        message["Subject"] = subject if subject.lower().startswith("re:") else f"Re: {subject}"
    except ValueError:  # an encoded name or subject that decodes to a line break
        raise MailError("This email's sender name or subject cannot go into a reply. Answer it from your mail app.") from None
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(domain=smtp.from_address.rpartition("@")[2] or None)
    message_id = message_id.strip()
    if MESSAGE_ID.fullmatch(message_id):
        message["In-Reply-To"] = message_id
        message["References"] = message_id
    message.set_content(text)
    return message


def recipients(typed: str) -> list[tuple[str, str]] | None:
    """The recipients typed in one field (To, Cc or Bcc): addresses or "Name <address>", separated by commas
    or semicolons, as (name, address); [] for none; None when the text does not parse or a part is not
    one plain address."""
    if len(typed) > MAX_TYPED:  # parsing megabytes would stall the server
        return None
    # getaddresses takes commas only, and reads an empty part ("bea@x.example, " while typing, or ", ,")
    # like one it could not parse: ("", ""). So the gaps go first, and every ("", "") left is a bad part.
    typed = SEPARATORS.sub(", ", typed.replace(";", ",")).strip(", \t\r\n")
    if not typed:
        return []
    found = getaddresses([typed])
    if not all(ADDRESS.fullmatch(address) for _, address in found):
        return None
    return [(_one_line(name)[:100], address) for name, address in found]


def without_repeats(*fields: list[tuple[str, str]]) -> list[list[tuple[str, str]]]:
    """The fields (To, Cc, Bcc in that order) with each address only the first time it comes, whatever its case."""
    seen: set[str] = set()
    kept = []
    for people in fields:
        kept.append([])
        for name, address in people:
            if address.lower() not in seen:
                seen.add(address.lower())
                kept[-1].append((name, address))
    return kept


def new_message(smtp: Smtp, to: Sequence[tuple[str, str]], cc: Sequence[tuple[str, str]], subject: str, text: str) -> EmailMessage:
    """A new email as it will leave: from the mailbox, to `to` and `cc` ((name, address) each), in no thread.
    The To line carries names when there are some: a bare To from a numbers-only domain (22112002.xyz)
    counts towards spam. Blind copies are never in the headers: send names them in the envelope only."""
    if not to or not all(ADDRESS.fullmatch(address) for _, address in (*to, *cc)):
        raise MailError("Write at least one address in To.")
    message = EmailMessage()
    try:
        message["From"] = formataddr((_one_line(smtp.from_name), smtp.from_address))
        message["To"] = _people(to)
        if cc:
            message["Cc"] = _people(cc)
        message["Subject"] = _one_line(subject) or "(no subject)"
    except ValueError:  # a name or subject that decodes to a line break
        raise MailError("This name or subject cannot go into an email.") from None
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(domain=smtp.from_address.rpartition("@")[2] or None)
    message.set_content(text)
    return message


def send(smtp: Smtp, password: str, message: EmailMessage, recipients: list[str]) -> None:
    """Deliver to exactly `recipients` (To, Cc and Bcc addresses, as checked), never to what the headers say."""

    def deliver():
        server = _open_smtp(smtp, password)
        try:
            server.send_message(message, from_addr=smtp.from_address, to_addrs=list(recipients))
        finally:
            server.quit()

    _smtp_errors(smtp, deliver)
