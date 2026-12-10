"""Sign-up checks of the email address and the password (app/emailcheck.py). No database and no real DNS."""
import dns.exception
import dns.resolver
import pytest

from app import emailcheck as ec


class _MX:
    def __init__(self, exchange):
        self.exchange = exchange


def _fake_dns(domain, kind):
    table = {("gmail.com", "MX"): [_MX("gmail-smtp-in.l.google.com.")], ("nullmx.org", "MX"): [_MX(".")],
             ("aonly.org", "A"): ["192.0.2.1"]}
    if domain == "nxdomain-zz.com":
        raise dns.resolver.NXDOMAIN()
    if domain == "dnsdown.org":
        raise dns.exception.Timeout()
    if (domain, kind) in table:
        return table[(domain, kind)]
    raise dns.resolver.NoAnswer()


@pytest.fixture
def dns_on(monkeypatch):
    monkeypatch.setenv("EMAIL_DOMAIN_CHECK", "on")
    monkeypatch.setattr(ec, "_resolve", _fake_dns)
    ec._cache.clear()
    ec._health[0] = 0.0
    yield
    ec._cache.clear()
    ec._health[0] = 0.0


@pytest.mark.parametrize("email", ["a@b.co", "first.last+tag@scarletmail.rutgers.edu", "x_y@sub.domain.org", "7abc@x1.io"])
def test_good_forms(monkeypatch, email):
    monkeypatch.setenv("EMAIL_DOMAIN_CHECK", "off")
    assert ec.email_problem(email) is None


@pytest.mark.parametrize("email", ["not-an-email", "a@b", "a@@b.com", "a b@c.com", "a..b@c.com", ".a@c.com", "a.@c.com",
                                   "a@-c.com", "a@c.c", "a@c..com", "@c.com", "a@c.com.", "a@c.123", "a'b@c.com"])
def test_bad_forms(monkeypatch, email):
    monkeypatch.setenv("EMAIL_DOMAIN_CHECK", "off")
    assert ec.email_problem(email) == ec.BAD_FORM


def test_domain_must_receive_mail(dns_on):
    assert ec.email_problem("p@gmail.com") is None            # has MX
    assert ec.email_problem("p@aonly.org") is None            # no MX, but an address
    assert ec.email_problem("p@nxdomain-zz.com") == ec.BAD_DOMAIN
    assert ec.email_problem("p@nullmx.org") == ec.BAD_DOMAIN   # says "no mail here"
    assert ec.email_problem("p@norecords.org") == ec.BAD_DOMAIN
    assert ec.email_problem("demo@crease.test") == ec.BAD_DOMAIN      # reserved ending
    assert ec.email_problem("x@mailinator.com") == ec.BAD_DOMAIN      # throw-away domain


def test_dns_faults_never_close_sign_up(dns_on, monkeypatch):
    assert ec.email_problem("p@dnsdown.org") is None  # no answer in time: accepted

    def says_no_to_everything(domain, kind):
        raise dns.resolver.NXDOMAIN()

    monkeypatch.setattr(ec, "_resolve", says_no_to_everything)
    ec._cache.clear()
    ec._health[0] = 0.0
    assert ec.email_problem("someone@rutgers.edu") is None  # the probe domain fails too, so "no" is not trusted


def test_domain_check_can_be_off(monkeypatch):
    monkeypatch.setenv("EMAIL_DOMAIN_CHECK", "off")
    assert ec.email_problem("demo-user@crease.test") is None


def test_password_rules():
    p = ec.password_problem
    assert p("seven77") == "Use at least 8 characters."
    assert p("onlyletters") == p("1234567890") == "Use at least 1 letter and 1 number."
    assert p("Password123") == "This password is too common. Choose another one."
    assert p("pranav2026x", "pranav@gmail.com") == "Do not use your email name in the password."
    assert p("abc-12345", "abc@gmail.com") is None  # a 3-letter name is too short to forbid
    assert p("test-password-1", "new-user@crease.test") is None
    assert p("a1" * 70) == "Use at most 128 characters."
