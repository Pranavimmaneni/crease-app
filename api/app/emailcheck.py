"""Sign-up checks for the email address and the password (10 Dec 2026). No mail is sent.

Email, in this order:
  1. Form: one @, a normal name part, a domain with a dot and a 2+ letter ending, no "..".
  2. The domain is not a reserved or throw-away one (example.com, *.test, mailinator.com, ...).
  3. The domain can receive mail: it has an MX record, or an A/AAAA record when it has no MX (RFC 5321).
     This proves the domain, not the mailbox. When DNS does not answer in 2 s, or when the resolver cannot
     find the mail servers of a well-known domain (the probe), the address is accepted: a DNS fault never
     closes sign-up.
Steps 2 and 3 are off with EMAIL_DOMAIN_CHECK=off (tests and the local server use addresses at crease.test).

Password: 8 to 128 characters, at least 1 letter and 1 number, not the email name, not a very common password.
"""
import os
import re
import threading
import time

from app.config import settings

PASSWORD_MIN, PASSWORD_MAX = 8, 128
EMAIL_FORM = re.compile(
    r"^[a-z0-9_%+-](?:[a-z0-9._%+-]{0,62}[a-z0-9_%+-])?@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
RESERVED_ENDINGS = ("test", "example", "invalid", "localhost", "local")
BLOCKED_DOMAINS = frozenset({
    "example.com", "example.org", "example.net", "test.com", "email.com", "mailinator.com", "guerrillamail.com",
    "10minutemail.com", "tempmail.com", "temp-mail.org", "yopmail.com", "trashmail.com", "sharklasers.com",
    "getnada.com", "throwawaymail.com", "fakeinbox.com", "dispostable.com", "maildrop.cc",
})
COMMON_PASSWORDS = frozenset({
    "password1", "password12", "password123", "passw0rd", "p@ssw0rd", "p@ssword1", "qwerty123", "qwertyuiop1",
    "1q2w3e4r", "1q2w3e4r5t", "1qaz2wsx", "zaq12wsx", "q1w2e3r4", "abc12345", "abc123456", "abcd1234", "a1234567",
    "12345678a", "1234567a", "test1234", "admin123", "welcome1", "welcome123", "letmein1", "letmein123", "changeme1",
    "iloveyou1", "monkey123", "dragon123", "football1", "baseball1", "superman1", "trustno1", "princess1",
    "sunshine1", "cricket123", "crease123", "crease2026", "rutgers123", "rutgers2026",
})
BAD_FORM = "Enter a valid email address."
BAD_DOMAIN = "This email domain cannot receive mail. Use your real email address."

_cache: dict[str, bool] = {}
_cache_lock = threading.Lock()


def domain_check_on() -> bool:
    """Default on. The environment wins over .env, so a test can change it."""
    value = os.environ.get("EMAIL_DOMAIN_CHECK", settings().get("EMAIL_DOMAIN_CHECK") or "on")
    return value.strip().lower() not in ("off", "0", "false", "no")


def _resolve(domain: str, kind: str) -> list:
    """DNS answers of one kind. Raises dns.resolver.NXDOMAIN / NoAnswer, or another error when DNS is down."""
    import dns.resolver

    resolver = dns.resolver.Resolver()
    resolver.timeout, resolver.lifetime = 2.0, 2.0
    return list(resolver.resolve(domain, kind))


def domain_receives_mail(domain: str) -> bool | None:
    """True or False from DNS; None when DNS did not give a clear answer (the caller then accepts the address)."""
    import dns.exception
    import dns.resolver

    try:
        answers = _resolve(domain, "MX")
        # A "null MX" (one record with the name ".") says: this domain takes no mail (RFC 7505).
        return not (len(answers) == 1 and str(answers[0].exchange) == ".")
    except dns.resolver.NXDOMAIN:
        return False
    except dns.resolver.NoAnswer:
        pass  # no MX: mail then goes to the A or AAAA address, if there is one
    except dns.exception.DNSException:
        return None
    for kind in ("A", "AAAA"):
        try:
            if _resolve(domain, kind):
                return True
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            continue
        except dns.exception.DNSException:
            return None
    return False


_health: list = [0.0, False]  # [checked at (monotonic s), DNS gave a good answer for a domain that we know has mail]
PROBE_DOMAIN = "gmail.com"


def _dns_works() -> bool:
    """A "no" from DNS counts only when the same resolver finds the mail servers of a well-known domain.
    Some networks answer "no such domain" for every name; without this probe they would close sign-up."""
    now = time.monotonic()
    if now - _health[0] > 300 or _health[0] == 0.0:
        try:
            good = bool(_resolve(PROBE_DOMAIN, "MX"))
        except Exception:  # noqa: BLE001
            good = False
        _health[0], _health[1] = now, good
    return _health[1]


def email_problem(email: str) -> str | None:
    """email: already lower case with no blanks around it (accounts.clean_email). None = accepted."""
    if not EMAIL_FORM.match(email) or ".." in email:
        return BAD_FORM
    if not domain_check_on():
        return None
    domain = email.rsplit("@", 1)[1]
    if domain in BLOCKED_DOMAINS or domain.rsplit(".", 1)[1] in RESERVED_ENDINGS:
        return BAD_DOMAIN
    with _cache_lock:
        known = _cache.get(domain)
    if known is None:
        try:
            known = domain_receives_mail(domain)
            if known is False and not _dns_works():
                known = None  # this resolver cannot be trusted now: accept the address
        except Exception:  # noqa: BLE001  (a fault in the DNS library must not close sign-up)
            known = None
        if known is not None:
            with _cache_lock:
                if len(_cache) > 5000:
                    _cache.clear()
                _cache[domain] = known
    return BAD_DOMAIN if known is False else None


def password_problem(password: str, email: str | None = None) -> str | None:
    if len(password) < PASSWORD_MIN:
        return f"Use at least {PASSWORD_MIN} characters."
    if len(password) > PASSWORD_MAX:
        return f"Use at most {PASSWORD_MAX} characters."
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        return "Use at least 1 letter and 1 number."
    low = password.lower()
    if low in COMMON_PASSWORDS:
        return "This password is too common. Choose another one."
    name = (email or "").split("@", 1)[0].lower()
    if email and (low == email.lower() or (len(name) >= 4 and name in low)):
        return "Do not use your email name in the password."
    return None
