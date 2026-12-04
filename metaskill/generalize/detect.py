"""Deterministic detection of personal and configuration values (design.md, section 3.2 step 2).

Each detector reads one SourceFile and yields Candidates. detect_file() runs the detectors
in priority order and keeps a candidate only if no earlier one already covers part of its
span, so `GITHUB_TOKEN="ghp_..."` is one GitHub-token finding named GITHUB_TOKEN, not also
a generic secret assignment. Only values with a recognizable shape are detected here.
Whether a plain string such as a team or project name is configuration is left to the
optional classifier in classify.py.

Nothing here modifies files. Credential values are masked in every Finding; the original
text is only reachable through the finding's span in the source file.
"""

from __future__ import annotations

import bisect
import hashlib
import re
import weakref
import zoneinfo
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

from .inventory import Inventory, SkippedFile, SourceFile, load_inventory

DETECTOR = "regex"
MASK = "********"
REDACTED = "[REDACTED:credential]"


class Category(StrEnum):
    EMAIL = "email"
    PHONE = "phone"
    CREDENTIAL = "credential"
    FILE_PATH = "file_path"
    REPOSITORY = "repository"
    # An internal hostname, a company's subdomain on a hosted service, or a private IP.
    ORGANIZATION_HOST = "organization_host"
    # A hard-coded value assigned to a configuration-like name, e.g. PROJECT_ID=my-project.
    CONFIGURATION = "configuration"
    # A reference to a variable by name, e.g. os.getenv("API_KEY"). It is already a
    # configuration interface, so it is reported but not replaced (design.md, section 3.2).
    ENVIRONMENT_VARIABLE = "environment_variable"
    # Free-form personal data found by an extra detector from an add-on plugin, such as a
    # name, street address, birth date, or ID or card number (see extras.py).
    PERSONAL_DATA = "personal_data"


class Action(StrEnum):
    """What generalization should do with a finding (design.md, section 3.2 step 4)."""

    REPLACE = "replace"  # high confidence: replace automatically
    REVIEW = "review"  # ambiguous: leave unchanged and list for a decision
    KEEP = "keep"  # already a configuration interface


REPLACE_THRESHOLD = 0.9


def action_for(category: Category, confidence: float) -> Action:
    if category is Category.ENVIRONMENT_VARIABLE:
        return Action.KEEP
    # A model's confidence does not separate its false alarms from real hits, so its
    # findings are never replaced without a decision.
    if category is Category.PERSONAL_DATA:
        return Action.REVIEW
    if category is Category.CREDENTIAL or confidence >= REPLACE_THRESHOLD:
        return Action.REPLACE
    return Action.REVIEW


class FileKind(StrEnum):
    CODE = "code"  # only quoted values are literals; bare values are expressions
    MARKDOWN = "markdown"  # assignments only count in frontmatter and fenced code
    DATA = "data"  # config, shell and other files, where bare values are literals
    DOTENV = "dotenv"  # every assignment is configuration


@dataclass(frozen=True)
class Candidate:
    start: int
    end: int
    category: Category
    rule: str
    confidence: float
    name: str = ""  # the variable or key the value is assigned to, when known
    prefix: str = ""  # public part of a credential kept in its masked value, e.g. "ghp_"
    # A span a rule recognized and rejected as a shared or example value, such as a 555
    # phone number. It is never reported, and assignments over it are not reported either.
    reserved: bool = False


@dataclass(frozen=True)
class Finding:
    id: str  # stable across runs; derived from location and rule, never the value
    file: str
    line: int  # 1-based, of the first character
    column: int  # 1-based
    start: int  # character offsets into the decoded file
    end: int
    value: str  # masked for credentials
    category: Category
    rule: str
    confidence: float
    action: Action
    detector: str = DETECTOR
    name: str = ""

    @property
    def sensitive(self) -> bool:
        return self.category in {Category.CREDENTIAL, Category.PERSONAL_DATA}

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "file": self.file,
            "line": self.line,
            "column": self.column,
            "start": self.start,
            "end": self.end,
            "value": self.value,
            "category": self.category.value,
            "rule": self.rule,
            "confidence": self.confidence,
            "action": self.action.value,
            "detector": self.detector,
            "name": self.name,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Finding:
        category = Category(data["category"])
        action = data.get("action")
        return Finding(
            id=data["id"],
            file=data["file"],
            line=data["line"],
            column=data["column"],
            start=data["start"],
            end=data["end"],
            value=data["value"],
            category=category,
            rule=data["rule"],
            confidence=data["confidence"],
            action=Action(action) if action else action_for(category, data["confidence"]),
            detector=data.get("detector", DETECTOR),
            name=data.get("name", ""),
        )


@dataclass
class ScanResult:
    root: Path
    files: list[SourceFile] = field(default_factory=list)
    skipped: list[SkippedFile] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Report form: file paths and findings, never file contents."""
        return {
            "files": [f.path for f in self.files],
            "skipped": [s.to_dict() for s in self.skipped],
            "findings": [f.to_dict() for f in self.findings],
        }


Detector = Callable[[SourceFile], Iterable[Candidate]]


# --- Shared value checks ----------------------------------------------------

_PLACEHOLDER_WORDS = (
    "your", "example", "changeme", "change_me", "placeholder", "redacted", "dummy",
    "xxxx", "...", "/path/to/", "owner/repo",
)
_LITERAL_WORDS = frozenset({
    "password", "pass", "secret", "token", "none", "null", "nil", "true", "false",
    "yes", "no", "undefined",
})


def _is_placeholder(value: str) -> bool:
    lower = value.lower()
    return (
        "{{" in value
        or "${" in value
        or value.startswith(("$", "%"))
        or (value.startswith("<") and value.endswith(">"))
        or (value.startswith("{") and value.endswith("}"))  # a template slot, e.g. {QUERY}
        or lower.startswith(("my-", "my_"))  # as in my-project or my_bucket
        or set(value) <= set("*xX.-_")
        or lower in _LITERAL_WORDS
        or any(word in lower for word in _PLACEHOLDER_WORDS)
    )


def _words(name: str) -> list[str]:
    """Split apiKey, API_KEY, api-key and config.api.key into lowercase words."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    return [w for w in re.split(r"[\s_.\-]+", spaced.lower()) if w]


# --- Pattern rules ------------------------------------------------------------

Grade = tuple[str, float]  # rule name and confidence


@dataclass(frozen=True)
class PatternRule:
    """A detector that reports each match of one regex.

    group selects which part of the match is the finding. A group named prefix, when
    present, is the public part of a credential shown in place of the whole value.
    keep drops a match. grade, when set, picks a more specific rule name and confidence
    for a match, or drops it by returning None. With reserve_dropped, a dropped match
    is yielded as a reserved Candidate, for rules whose drops are known shared or example
    values that must not resurface as configuration.
    """

    rule: str
    category: Category
    confidence: float
    pattern: re.Pattern[str]
    group: int | str = 0
    keep: Callable[[re.Match[str]], bool] = lambda match: True
    grade: Callable[[re.Match[str], SourceFile], Grade | None] | None = None
    reserve_dropped: bool = False

    def __call__(self, source: SourceFile) -> Iterator[Candidate]:
        for match in self.pattern.finditer(source.text):
            graded = None
            if self.keep(match):
                graded = self.grade(match, source) if self.grade else (self.rule, self.confidence)
            if graded is None:
                if self.reserve_dropped:
                    yield Candidate(match.start(self.group), match.end(self.group),
                                    self.category, self.rule, self.confidence, reserved=True)
                continue
            yield Candidate(
                start=match.start(self.group),
                end=match.end(self.group),
                category=self.category,
                rule=graded[0],
                confidence=graded[1],
                prefix=match.groupdict().get("prefix") or "",
            )


def _is_continued(text: str, newline: int) -> bool:
    """Whether the line ending at text[newline] ends with a backslash, for \\n or \\r\\n."""
    end = newline - 1 if newline and text[newline - 1] == "\r" else newline
    return end > 0 and text[end - 1] == "\\"


def _command_before(match: re.Match[str]) -> str:
    """The text before a match on its line, including lines continued with a backslash."""
    text = match.string
    start = text.rfind("\n", 0, match.start()) + 1
    while start and _is_continued(text, start - 1):
        start = text.rfind("\n", 0, start - 1) + 1
    return text[start:match.start()]


def _is_real_token(match: re.Match[str]) -> bool:
    """False for documentation fillers such as sk-xxxxxxxx or AKIAIOSFODNN7EXAMPLE.

    The longest alphanumeric run is checked so that a filler in the secret part of a
    multi-part token, as in .../T00000000/B00000000/XXXXXXXXXXXXXXXX, is caught too.
    """
    body = match[0][len(match.groupdict().get("prefix") or ""):]
    longest = max(re.findall(r"[A-Za-z0-9]+", body), key=len, default="")
    return len(set(longest.lower())) > 1 and "example" not in body.lower()


def _is_random_key(match: re.Match[str]) -> bool:
    """For loose shapes such as sk-..., which hyphenated words also have.

    sk-learn-compatible-estimators-package is words; a real key has a long run of
    letters and digits.
    """
    body = match[0][len(match["prefix"]):]
    longest = max(re.findall(r"[A-Za-z0-9]+", body), key=len, default="")
    return (_is_real_token(match) and len(longest) >= 16
            and any(c.isdigit() for c in longest) and any(c.isalpha() for c in longest))


def _is_real_private_key(match: re.Match[str]) -> bool:
    """False for a key block whose body is a placeholder such as <your key here>."""
    body = match[0][len(match["prefix"]):match[0].rfind("-----END")]
    return re.search(r"[A-Za-z0-9+/=]{16,}", body) is not None


def _credential(rule: str, pattern: str, **kwargs: Any) -> PatternRule:
    kwargs.setdefault("keep", _is_real_token)
    return PatternRule(rule, Category.CREDENTIAL, 1.0, re.compile(pattern), **kwargs)


CREDENTIAL_RULES = [
    _credential(
        "private_key",
        r"(?P<prefix>-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----)[\s\S]*?"
        r"-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----",
        keep=_is_real_private_key),
    _credential("github_token", r"(?<![A-Za-z0-9_])(?P<prefix>gh[pousr]_)[A-Za-z0-9]{36}(?!\w)"),
    _credential(
        "github_fine_grained_token",
        r"(?<![A-Za-z0-9_])(?P<prefix>github_pat_)[A-Za-z0-9]{22}_[A-Za-z0-9]{59}(?!\w)"),
    _credential("aws_access_key_id", r"(?<![A-Z0-9])(?P<prefix>A(?:KIA|SIA))[A-Z0-9]{16}(?![A-Z0-9])"),
    _credential("slack_token", r"(?<![\w-])(?P<prefix>xox[abposr]-)[A-Za-z0-9-]{10,}(?![\w-])"),
    _credential("google_api_key", r"(?<![\w-])(?P<prefix>AIza)[\w-]{35}(?![\w-])"),
    _credential(
        "sk_api_key",  # OpenAI and Anthropic style
        r"(?<![\w-])(?P<prefix>sk-(?:(?:proj|svcacct|admin)-|ant-(?:api|admin)\d\d-)?)"
        r"[A-Za-z0-9_-]{20,}(?![\w-])",
        keep=_is_random_key),
    _credential("stripe_secret_key", r"(?<!\w)(?P<prefix>[sr]k_live_)[A-Za-z0-9]{20,}(?!\w)"),
    _credential("huggingface_token", r"(?<![\w-])(?P<prefix>hf_)[A-Za-z0-9]{30,}(?!\w)"),
    _credential("npm_token", r"(?<![\w-])(?P<prefix>npm_)[A-Za-z0-9]{36}(?!\w)"),
    _credential("gitlab_token", r"(?<![\w-])(?P<prefix>glpat-)[A-Za-z0-9_-]{20,}(?![\w-])"),
    _credential("pypi_token", r"(?<![\w-])(?P<prefix>pypi-)AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}"),
    _credential("sendgrid_key", r"(?<![\w-])(?P<prefix>SG\.)[\w-]{22}\.[\w-]{43}(?![\w-])"),
    _credential(
        "slack_webhook",
        r"(?P<prefix>https://hooks\.slack\.com/services/)T[A-Z0-9]{6,}/B[A-Z0-9]{6,}/"
        r"[A-Za-z0-9]{16,}"),
    _credential(
        "discord_webhook",
        r"(?P<prefix>https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/)\d{15,20}/"
        r"[\w-]{40,}"),
    _credential(
        "jwt",
        r"(?<![\w-])(?P<prefix>eyJ)[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}(?![\w-])"),
    _credential(
        "url_password",  # scheme://user:password@host; only the password is the finding
        r"\b[a-z][a-z0-9+.-]*://[^\s:/@'\"]+:(?P<secret>[^\s@/'\"]+)@[^\s/'\"]",
        group="secret",
        keep=lambda m: not _is_placeholder(m["secret"])),
]


_GIT_HOSTS = r"github\.com|gitlab\.com|bitbucket\.org"
# First path segments that are site pages rather than an owner, e.g. github.com/settings/tokens.
_RESERVED_OWNERS = frozenset({
    "about", "apps", "collections", "contact", "customer-stories", "enterprise", "explore",
    "features", "issues", "login", "marketplace", "new", "notifications", "orgs", "pricing",
    "pulls", "readme", "search", "security", "settings", "site", "sponsors", "topics",
    "trending",
})
_PLACEHOLDER_OWNERS = frozenset({
    "owner", "user", "username", "org", "organization", "you", "your-org", "your-username",
    "yourname", "example",
})
_PLACEHOLDER_REPOS = frozenset({"repo", "repository", "your-repo", "example"})


def _is_real_repository(match: re.Match[str]) -> bool:
    owner, repo = match["owner"].lower(), match["repo"].lower().removesuffix(".git")
    return (owner not in _RESERVED_OWNERS
            and owner not in _PLACEHOLDER_OWNERS
            and repo not in _PLACEHOLDER_REPOS)


# Paths below a repository that cite one of its pages rather than use the repository.
_REPOSITORY_PAGE = re.compile(
    r"/(?:blob|tree|issues|pull|pulls|releases|wiki|discussions|commit|commits|compare|"
    r"actions|raw|tags|graphs)\b|#")


def _grade_repository(match: re.Match[str], source: SourceFile) -> Grade:
    """A repository cited in documentation is less likely to be configuration.

    Cited means linked from markdown prose, or a link to one of its pages. A repository
    in a command, a config file or code (git clone, pip install git+...) is used.
    """
    text, start, end = match.string, match.start(), match.end()
    cited = (text[max(start - 2, 0):start] == "](" or text[start - 1:start] == "<"
             or _REPOSITORY_PAGE.match(text, end) is not None
             or (file_kind(source) is FileKind.MARKDOWN
                 and not any(s <= start < e for s, e, _ in _assignment_regions(source))))
    return ("repository_reference", 0.3) if cited else ("repository_url", 0.6)


REPOSITORY_RULE = PatternRule(
    "repository_url",
    Category.REPOSITORY,
    0.6,  # a public repository may be reusable documentation
    re.compile(
        rf"(?<![\w.@-])(?:(?:https?|ssh|git)://(?:[\w.-]+@)?|git@)?(?:www\.)?(?:{_GIT_HOSTS})"
        r"[/:](?P<owner>[\w.-]+)/(?P<repo>[\w-]+(?:\.[\w-]+)*)(?![\w-])"),
    keep=_is_real_repository,
    grade=_grade_repository,
    reserve_dropped=True,
)


_RESERVED_EMAIL_DOMAINS = ("example.com", "example.org", "example.net")
_RESERVED_EMAIL_TLDS = frozenset({"example", "test", "invalid", "localhost"})
_PLACEHOLDER_LOCAL_PARTS = frozenset({
    "you", "your", "yourname", "your.name", "your_name", "youremail", "your.email",
    "username", "name", "someone", "somebody", "me", "email", "work", "personal",
})
# Shared mailboxes of an organization, usually published, rather than a person's address.
_ROLE_LOCAL_PARTS = frozenset({
    "privacy", "privacyrequest", "support", "help", "info", "contact", "sales", "security",
    "abuse", "noreply", "no-reply", "donotreply", "do-not-reply", "postmaster", "webmaster",
    "hostmaster", "legal", "press", "media", "hello", "feedback", "billing", "dpo", "gdpr",
    "optout", "opt-out", "careers", "jobs", "team", "admin", "office", "marketing",
    "partners", "notifications", "alerts", "service", "enquiries", "inquiries",
    "customer-service", "customerservice", "customer.service", "privacy-request",
    "accounting", "accounts", "finance", "hr", "payroll",
})
# Stock names used in documentation and tests.
_SAMPLE_LOCAL_PARTS = frozenset({
    "alice", "bob", "carol", "charlie", "dave", "eve", "mallory", "trent", "john.doe",
    "jane.doe", "johndoe", "janedoe", "jdoe", "john", "jane", "john.smith", "jane.smith",
    "jsmith", "foo", "bar", "test", "demo", "sample", "boss",
})
_SSH_COMMAND = re.compile(r"\b(?:ssh|scp|sftp|rsync|mosh)\b")


def _is_real_email(match: re.Match[str]) -> bool:
    domain, local = match["domain"].lower(), match["local"].lower()
    if local == "git":  # git@github.com:owner/repo SSH syntax
        return False
    if local in _PLACEHOLDER_LOCAL_PARTS or _is_placeholder(local):
        return False
    if domain.rsplit(".", 1)[-1] in _RESERVED_EMAIL_TLDS:
        return False
    return not any(domain == d or domain.endswith("." + d) for d in _RESERVED_EMAIL_DOMAINS)


def _grade_email(match: re.Match[str], source: SourceFile) -> Grade:
    local = match["local"].lower()
    if _SSH_COMMAND.search(_command_before(match)):
        return "ssh_destination", 0.5  # user@host for a remote login, not a mailbox
    if local in _ROLE_LOCAL_PARTS:
        return "role_email", 0.5
    if local in _SAMPLE_LOCAL_PARTS:
        return "sample_email", 0.5
    return "email", 0.9


EMAIL_RULE = PatternRule(
    "email",
    Category.EMAIL,
    0.9,
    re.compile(
        r"(?<![\w.+%-])(?P<local>[A-Za-z0-9][\w.+%-]*)@"
        r"(?P<domain>[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})(?![\w-]|\.[\w-])"),
    keep=_is_real_email,
    grade=_grade_email,
    reserve_dropped=True,
)


# --- Phone numbers ------------------------------------------------------------

_TOLL_FREE_AREA_CODES = frozenset({"800", "833", "844", "855", "866", "877", "888"})


def _grade_phone(match: re.Match[str], source: SourceFile) -> Grade | None:
    """Drop numbers that cannot be real or are reserved for examples, e.g. 555-0123.

    North American numbers, whether written +1 702 555 1234 or (702) 555-1234, are
    checked against the numbering plan. Other international numbers only by length.
    """
    digits = re.sub(r"\D", "", match[0])
    if match["intl"]:
        if not 8 <= len(digits) <= 15 or match[0].count(".") == 1:  # +4.0767 is a number
            return None
        national = digits[1:] if digits.startswith("1") else None
        if national is not None and len(national) != 10:
            return None
    else:
        national = digits[-10:]
    if len(set(digits)) <= 2 or "1234567" in digits:
        return None
    if national is not None:
        area, exchange = national[:3], national[3:6]
        if area[0] in "01" or exchange[0] in "01" or "555" in (area, exchange):
            return None
        if area in _TOLL_FREE_AREA_CODES:
            return "toll_free_phone", 0.5  # a business line, usually published
    return "phone_number", 0.9


PHONE_RULE = PatternRule(
    "phone_number",
    Category.PHONE,
    0.9,
    re.compile(
        r"(?<![\w+./-])"
        r"(?:(?P<intl>\+\d{1,3}(?:[ .-]?\(?\d{1,4}\)?){1,6})"
        r"|(?:1[ .-])?(?:\(\d{3}\)[ .-]?|\d{3}[.-])\d{3}[.-]\d{4})"
        r"(?![\w-]|[.:]\d)"),
    grade=_grade_phone,
    reserve_dropped=True,
)


# Usernames that stand for "whoever runs this": documentation placeholders, shared
# accounts, and the default users of CI runners and cloud images.
_GENERIC_USERS = frozenset({
    "user", "username", "you", "yourname", "your-name", "your_name", "yourusername", "me",
    "name", "example", "shared", "runner", "guest", "default", "public", "ubuntu", "ec2-user",
})


def _is_personal_home(match: re.Match[str]) -> bool:
    return match["user"].lower() not in _GENERIC_USERS


# --- Organization hosts -------------------------------------------------------

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
# Hosts every Docker or cloud user shares, so not specific to one organization.
_SHARED_INTERNAL_HOSTS = frozenset({
    "host.docker.internal", "gateway.docker.internal", "kubernetes.docker.internal",
    "host.containers.internal", "metadata.google.internal",
})
# Python, Java and Go lines that name packages, where a.b.internal is a module.
_IMPORT_LINE = re.compile(r"[ \t]*(?:import|package)[ \t]|[ \t]*from[ \t]+\S+[ \t]+import\b")


def _is_org_internal_host(match: re.Match[str]) -> bool:
    host = match["host"].lower()
    if host in _SHARED_INTERNAL_HOSTS or _is_placeholder(host):
        return False
    text = match.string
    if _IMPORT_LINE.match(text, text.rfind("\n", 0, match.start()) + 1):
        return False  # a package path such as google.protobuf.internal
    if match["tld"].lower() != "local":
        return True
    # .local is also a common attribute name (threading.local), so it needs URL context.
    return (text[max(match.start() - 3, 0):match.start()] == "://"
            or text[match.start() - 1:match.start()] == "@"
            or re.match(r":\d", text[match.end():match.end() + 2]) is not None)


# Hosted services where the first label of the hostname names the customer.
_TENANT_SUFFIXES = (
    r"atlassian\.net|slack\.com|zendesk\.com|sharepoint\.com|okta\.com|oktapreview\.com|"
    r"auth0\.com|my\.salesforce\.com|lightning\.force\.com|myshopify\.com|freshdesk\.com|"
    r"service-now\.com|ghe\.com|visualstudio\.com|azurewebsites\.net|blob\.core\.windows\.net|"
    r"vault\.azure\.net|database\.windows\.net|firebaseio\.com|firebaseapp\.com|supabase\.co|"
    r"herokuapp\.com|vercel\.app|netlify\.app|github\.io|gitlab\.io|snowflakecomputing\.com|"
    r"cloud\.databricks\.com|grafana\.net|sentry\.io|pagerduty\.com|notion\.site|"
    r"workers\.dev|pages\.dev|onrender\.com|fly\.dev|awsapps\.com|"
    r"s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com"
)
# First labels that are the service's own pages, or stand for "your company".
_NOT_TENANTS = frozenset({
    "www", "api", "app", "apps", "docs", "doc", "help", "support", "status", "developer",
    "developers", "dev", "login", "auth", "hooks", "files", "cdn", "static", "community",
    "blog", "admin", "id", "accounts", "account", "dashboard", "console", "portal", "my",
    "ingest", "us", "eu", "global", "marketplace", "partners", "trust", "security", "s3",
    "company", "yourcompany", "tenant", "yourtenant", "org", "yourorg", "team", "yourteam",
    "workspace", "yourworkspace", "subdomain", "yourdomain", "domain", "store", "shop",
    "mystore", "myshop", "myapp", "mysite", "myproject", "myorg", "mycompany", "project",
    "username", "user", "acme", "bucket", "mybucket", "name",
})


def _is_tenant_host(match: re.Match[str]) -> bool:
    tenant = match["tenant"].lower()
    return tenant not in _NOT_TENANTS and not _is_placeholder(tenant)


def _grade_tenant_host(match: re.Match[str], source: SourceFile) -> Grade:
    # GitHub and GitLab Pages sites are nearly always a project's public documentation.
    if match[0].lower().endswith((".github.io", ".gitlab.io")):
        return "pages_host", 0.3
    return "saas_tenant_host", 0.7


# Gateway, network and broadcast addresses appear in every router manual.
def _is_specific_private_ip(match: re.Match[str]) -> bool:
    octets = [int(o) for o in match[0].split(".")]
    return all(o <= 255 for o in octets) and octets[-1] not in (0, 1, 255)


# Account IDs AWS uses in its own documentation.
_SAMPLE_AWS_ACCOUNTS = frozenset({
    "123456789012", "111122223333", "444455556666", "012345678901", "210987654321",
})


def _is_real_aws_account(match: re.Match[str]) -> bool:
    account = match["account"]
    return account not in _SAMPLE_AWS_ACCOUNTS and len(set(account)) > 1


ORGANIZATION_RULES = [
    PatternRule(
        "internal_host",
        Category.ORGANIZATION_HOST,
        0.7,
        re.compile(
            rf"(?<![\w.-])(?P<host>(?:{_LABEL}\.)+"
            r"(?P<tld>internal|corp|lan|intranet|localdomain|home\.arpa|local))"
            r"(?![\w-]|\.[a-z0-9])",
            re.IGNORECASE),
        group="host",
        keep=_is_org_internal_host,
    ),
    PatternRule(
        "saas_tenant_host",
        Category.ORGANIZATION_HOST,
        0.7,
        re.compile(
            rf"(?<![\w.-])(?P<tenant>{_LABEL})\.(?:{_LABEL}\.)*?(?:{_TENANT_SUFFIXES})"
            r"(?![\w-]|\.[a-z0-9])",
            re.IGNORECASE),
        keep=_is_tenant_host,
        grade=_grade_tenant_host,
        reserve_dropped=True,
    ),
    PatternRule(
        "private_ip",
        Category.ORGANIZATION_HOST,
        0.5,  # often an example LAN address
        re.compile(
            r"(?<![\w.])(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}"
            r"(?![\w]|\.\d|/\d)"),
        keep=_is_specific_private_ip,
        reserve_dropped=True,
    ),
    PatternRule(
        "aws_account_id",
        Category.CONFIGURATION,
        0.8,
        re.compile(r"\barn:aws[\w-]*:[\w-]+:[\w-]*:(?P<account>\d{12}):"),
        group="account",
        keep=_is_real_aws_account,
        reserve_dropped=True,
    ),
]


# --- Workspace settings -------------------------------------------------------
#
# Values with a recognizable shape that name one team's setup: a storage bucket, a chat
# channel, a tracker project, a currency or a time zone. The shapes and the line words
# that must surround them are those Config Cleanliness checks (evaluate/config_separation.py).
# None is replaced without a decision: a public dataset bucket or a channel every
# workspace has is shaped the same as a team's own.

# A line that says it shows an example, whose values are the example's.
_EXAMPLE_LINE = re.compile(
    r"\be\.g\.|for example|for instance|\bexample\b|\bsample\b|\bplaceholder\b|\bsuch as\b",
    re.IGNORECASE)
# Filler words, each a whole part of the name (split at -, _ and .): s3://test-data is an
# example, s3://contest-results is not. A leading my- or my_ is _is_placeholder's.
_EXAMPLE_VALUE = re.compile(
    r"(?<![a-z0-9])(?:examples?|samples?|your|acme|foo|bar|test|dummy|fake|placeholder|xxx|"
    r"whatever|name|bucket-?name|(?:source|dest|destination|target|input|output|other|some)"
    r"-bucket)(?![a-z0-9])",
    re.IGNORECASE)
# Line words, each a whole word, read on the line with the match taken out
# (_in_context): "ping" is not in "mapping", and #release-notes is not its own cue.
_CHANNEL_LINE = re.compile(
    r"\b(?:slack|channels?|post(?:s|ed|ing)?|notif(?:y|ies|ied|ication|ications)|"
    r"announce(?:s|d|ment|ments)?|alerts?|teams|discord|notes?|updates?|messages?|"
    r"pings?|escalat(?:e|es|ed|ion|ions)|status)\b",
    re.IGNORECASE)
_CURRENCY_LINE = re.compile(
    r"\b(?:amounts?|prices?|pricing|costs?|currenc(?:y|ies)|figures?|budgets?|invoices?|"
    r"pay|paid|payments?|payouts?|reports?|totals?|fees?)\b",
    re.IGNORECASE)
_PROJECT_LINE = re.compile(
    r"\b(?:jira|projects?|boards?|issues?|tickets?|spaces?|queues?)\b", re.IGNORECASE)
# Not USD: it is the default of most APIs and price fields, so it names no one's setup.
_CURRENCIES = frozenset({
    "EUR", "GBP", "CHF", "NOK", "SEK", "DKK", "JPY", "CNY", "INR", "CAD", "AUD", "BRL",
    "SGD", "NZD", "ZAR", "MXN", "PLN", "CZK", "HUF",
})
# Keys of the KEY-123 shape that are standards, versions or documentation fillers.
_NOT_PROJECT_KEYS = frozenset({
    "PROJ", "ABC", "KEY", "TEST", "DEMO", "ISSUE", "JIRA", "TICKET", "XXX", "FOO", "BAR", "EX",
    "TASK", "BUG", "EPIC", "STORY", "SUBTASK", "PR", "ID", "UTF", "ISO", "RFC", "CVE", "SHA", "MD", "CWE", "PEP", "GPT",
    "HTTP", "TLS", "SSL", "ES", "AES", "RSA", "WCAG", "IEEE", "ECMA", "ADR", "RFD", "X", "Y",
    "Z",
})
# Words after # that are code or markup, not channels.
_NOT_CHANNELS = frozenset({
    "include", "define", "undef", "ifdef", "ifndef", "endif", "elif", "else", "pragma",
    "region", "endregion", "import", "error", "warning", "line", "noqa", "todo", "fixme",
    "type", "channel", "channel_id", "channel-name",
    "general", "random",  # every Slack workspace has them
})


def _line_of(match: re.Match[str]) -> str:
    text = match.string
    start = text.rfind("\n", 0, match.start()) + 1
    end = text.find("\n", match.end())
    return text[start:end if end != -1 else len(text)]


def _in_context(line_words: re.Pattern[str] | None) -> Callable[[re.Match[str]], bool]:
    """A keep check: the match is not an example, and its line has one of line_words
    outside the match itself (BOARD-12 or #release-notes is not its own cue)."""
    def keep(match: re.Match[str]) -> bool:
        line = _line_of(match)
        if _EXAMPLE_LINE.search(line):
            return False
        if line_words is None:
            return True
        start = match.start() - (match.string.rfind("\n", 0, match.start()) + 1)
        rest = line[:start] + " " + line[start + len(match[0]):]
        return line_words.search(rest) is not None
    return keep


def _is_team_bucket(match: re.Match[str]) -> bool:
    name = match["bucket"]
    return (_in_context(None)(match) and not _is_placeholder(name)
            and not _EXAMPLE_VALUE.search(name))


def _is_team_channel(match: re.Match[str]) -> bool:
    name = match["channel"].lower()
    return (_in_context(_CHANNEL_LINE)(match) and name not in _NOT_CHANNELS
            and re.fullmatch(r"[0-9a-f]{3,8}", name) is None  # a hex colour such as #fafafa
            and not _EXAMPLE_VALUE.search(name))


def _is_team_project_key(match: re.Match[str]) -> bool:
    key = match["key"]
    return (key not in _NOT_PROJECT_KEYS and not key.startswith("MY")
            and _in_context(_PROJECT_LINE)(match))


def _is_currency(match: re.Match[str]) -> bool:
    return match[0] in _CURRENCIES and _in_context(_CURRENCY_LINE)(match)


# The IANA names this Python knows. Empty where it has no time zone data (Windows without
# the tzdata package); then the shape alone decides, and Asia/Pacific gets through.
_TIME_ZONES = frozenset(zoneinfo.available_timezones())


def _is_time_zone(match: re.Match[str]) -> bool:
    return ((not _TIME_ZONES or match[0] in _TIME_ZONES) and _in_context(None)(match))


WORKSPACE_RULES = [
    PatternRule(
        "storage_bucket",
        Category.CONFIGURATION,
        0.7,
        re.compile(
            r"(?<![\w-])(?:s3|gs|az|abfss?|wasbs?)://"
            r"(?P<bucket>[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?)(?![\w-])",
            re.IGNORECASE),
        keep=_is_team_bucket,
    ),
    PatternRule(
        "chat_channel",
        Category.CONFIGURATION,
        0.7,
        # Not a fragment (page#part), an entity (&#38;), a Markdown anchor ](#part), a
        # heading id {#part}, a link href="#part", a wiki link [[#part]] or a Slack
        # mention <#C123>.
        re.compile(r"(?<![\w&/#\[<{])(?<!\]\()(?<!href=\")(?<!href=')#(?P<channel>[a-z][a-z0-9_-]{2,}[a-z0-9])(?![\w-])",
                   re.IGNORECASE),
        group="channel",
        keep=_is_team_channel,
    ),
    PatternRule(
        "issue_project_key",
        Category.CONFIGURATION,
        0.6,
        re.compile(r"(?<![\w-])(?P<key>[A-Z][A-Z0-9]{1,9})-\d+(?![\w-])"),
        group="key",
        keep=_is_team_project_key,
    ),
    PatternRule(
        "currency",
        Category.CONFIGURATION,
        0.6,
        re.compile(r"(?<![\w-])[A-Z]{3}(?![\w-])"),
        keep=_is_currency,
    ),
    PatternRule(
        "time_zone",
        Category.CONFIGURATION,
        0.7,
        re.compile(
            r"(?<![\w/])(?:Africa|America|Antarctica|Asia|Atlantic|Australia|Europe|Indian|"
            # Not followed by a capitalised word: "Australia/New Zealand" is a phrase,
            # and approving Australia/New would splice it. Checked here, not only against
            # zoneinfo, which is empty on Windows without tzdata.
            r"Pacific)/[A-Z][A-Za-z_-]+(?:/[A-Z][A-Za-z_-]+)?(?![\w/-])(?! [A-Z][a-z])"),
        keep=_is_time_zone,
    ),
]


# A path segment run that does not end in sentence punctuation.
_UNIX_TAIL = r"(?:/(?:[^\s\"'`<>|;,(){}\[\]]*[^\s\"'`<>|;,(){}\[\].:!?])?)?"
_WIN_SEP = r"(?:\\{1,2}|/)"
_WIN_TAIL = (rf"(?:{_WIN_SEP}(?:[^\s\"'`<>|*?;,(){{}}\[\]]*"
             r"[^\s\"'`<>|*?;,(){}\[\].:!\\])?)?")

FILE_PATH_RULES = [
    # Before the Unix rule, which would otherwise claim the /Users/... part of D:/Users/...
    PatternRule(
        "windows_home_path",
        Category.FILE_PATH,
        0.9,
        re.compile(
            rf"(?<![\w])[A-Za-z]:{_WIN_SEP}(?:Users|Documents and Settings){_WIN_SEP}"
            rf"(?P<user>[^\\/\s\"'`<>|:*?]*[^\\/\s\"'`<>|:*?.]){_WIN_TAIL}",
            re.IGNORECASE),
        keep=_is_personal_home,
    ),
    PatternRule(
        "unix_home_path",
        Category.FILE_PATH,
        0.9,
        re.compile(
            r"(?<![\w.~$-])/(?:Users|home)/"
            rf"(?P<user>[A-Za-z0-9_-](?:[A-Za-z0-9._-]*[A-Za-z0-9_-])?){_UNIX_TAIL}"),
        keep=_is_personal_home,
    ),
]


# --- Assignments --------------------------------------------------------------

_SECRET_WORDS = frozenset({
    "token", "secret", "password", "passwd", "pwd", "passphrase", "apikey", "credential",
    "credentials",
})
_SECRET_PAIRS = frozenset({("api", "key"), ("access", "key"), ("private", "key"), ("auth", "key")})
# A name with any of these describes a secret rather than holding one, e.g. token_url.
_NOT_SECRET_WORDS = frozenset({
    "url", "uri", "endpoint", "path", "file", "dir", "env", "var", "type", "name", "header",
    "count", "limit", "length", "size", "max", "min", "id", "prompt", "description", "help",
    "field", "source",
})
# A name ending in one of these holds a location; only absolute ones are user-specific.
_PATH_WORDS = frozenset({"path", "dir", "directory", "folder"})
# A name ending in one of these is a setting about the thing, e.g. bucket_size.
_NOT_CONFIG_LAST_WORDS = frozenset({
    "size", "count", "limit", "timeout", "preference", "service", "mode", "type", "format",
    "enabled", "level", "version", "port", "interval", "retries", "delay", "ttl", "agent",
})
_TYPE_NAMES = frozenset({
    "str", "string", "int", "integer", "bool", "boolean", "float", "number", "list", "dict",
    "object", "array", "any", "path", "none",
})
# Values every installation shares: HTTP methods and stock account names.
_GENERIC_VALUES = frozenset({
    "get", "post", "put", "patch", "delete", "head", "options", "user", "admin", "root",
    "postgres", "default", "guest", "test", "demo", "sample",
    "__token__",  # the username PyPI expects with an API token
})
# Public mail endpoints from provider setup guides. Every user of the provider has the same
# host, so a template keeps it; which provider a user picks is a separate value, if any.
_PROVIDER_HOSTS = frozenset({
    "imap.gmail.com", "smtp.gmail.com", "pop.gmail.com",
    "imap.mail.me.com", "smtp.mail.me.com",
    "outlook.office365.com", "smtp.office365.com", "imap-mail.outlook.com",
    "smtp-mail.outlook.com", "imap.mail.yahoo.com", "smtp.mail.yahoo.com",
    "imap.fastmail.com", "smtp.fastmail.com", "imap.zoho.com", "smtp.zoho.com",
})
_LOCAL_HOST = re.compile(
    r"(?:[a-z][a-z0-9+.-]*://(?:[^\s/@]+@)?)?(?:localhost|127\.0\.0\.1|0\.0\.0\.0)(?::\d+)?(?:/\S*)?")
_ABSOLUTE_PATH = re.compile(r"/|[A-Za-z]:[\\/]|\\\\")
_CONFIG_WORDS = frozenset({
    "path", "dir", "directory", "folder", "repo", "repository", "project", "account", "org",
    "organization", "organisation", "tenant", "workspace", "bucket", "region", "zone",
    "endpoint", "host", "hostname", "domain", "owner", "team", "channel", "user", "username",
    "email", "cluster", "namespace", "database", "db", "server", "phone", "mobile",
})

_ASSIGNMENT = re.compile(
    r"""(?<![\w.$])(?<!\$\{)(?P<q>["']?)(?P<name>[A-Za-z_][\w.-]*)(?P=q)[ \t]*"""
    r"""(?P<sep>:=|[:=])[ \t]*"""
    r"""(?:"(?P<dq>[^"\n]*)"|'(?P<sq>[^'\n]*)'|(?P<bare>[^\s"'#,;(){}\[\]]+))""")
_FENCE = re.compile(
    r"^[ \t]*(?P<fence>`{3,}|~{3,})[ \t]*(?P<lang>[\w+-]*)[^\r\n]*\r?\n(?P<body>.*?)"
    r"(?:^[ \t]*(?P=fence)[ \t]*\r?$|\Z)",
    re.MULTILINE | re.DOTALL)
_FRONTMATTER = re.compile(r"\A\ufeff?---[ \t]*\r?\n(?P<body>.*?)^---[ \t]*\r?$",
                          re.MULTILINE | re.DOTALL)
_CODE_LANGS = frozenset({"python", "py", "javascript", "js", "typescript", "ts", "node"})
_CODE_SUFFIXES = frozenset({".py", ".js", ".ts"})
_ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]*")
_IDENTIFIER_CHAIN = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")
_FILE_WITH_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,5}")


def file_kind(source: SourceFile) -> FileKind:
    path = Path(source.path)
    if (path.name in (".env", ".envrc") or path.name.startswith(".env.")
            or path.suffix.lower() == ".env"):
        return FileKind.DOTENV
    suffix = path.suffix.lower()
    if suffix in _CODE_SUFFIXES:
        return FileKind.CODE
    if suffix == ".md":
        return FileKind.MARKDOWN
    if not suffix and source.text.startswith("#!"):
        shebang = source.text.split("\n", 1)[0]
        if "python" in shebang or "node" in shebang:
            return FileKind.CODE
    return FileKind.DATA


Regions = tuple[tuple[int, int, FileKind], ...]
# Held only as long as the SourceFile itself, so no file text outlives its scan.
_REGIONS: weakref.WeakKeyDictionary[SourceFile, Regions] = weakref.WeakKeyDictionary()


def _assignment_regions(source: SourceFile) -> Regions:
    """Spans of the file where key/value assignments are read, and how to read them."""
    regions = _REGIONS.get(source)
    if regions is None:
        regions = _REGIONS[source] = _find_assignment_regions(source)
    return regions


def _find_assignment_regions(source: SourceFile) -> Regions:
    kind = file_kind(source)
    if kind is not FileKind.MARKDOWN:
        return ((0, len(source.text), kind),)
    regions = []
    frontmatter = _FRONTMATTER.match(source.text)
    if frontmatter:
        regions.append((frontmatter.start("body"), frontmatter.end("body"), FileKind.DATA))
    for fence in _FENCE.finditer(source.text):
        lang = FileKind.CODE if fence["lang"].lower() in _CODE_LANGS else FileKind.DATA
        regions.append((fence.start("body"), fence.end("body"), lang))
    return tuple(regions)


def _is_secret_name(words: list[str]) -> bool:
    if any(w in _NOT_SECRET_WORDS for w in words):
        return False
    return (any(w in _SECRET_WORDS for w in words)
            or any(pair in _SECRET_PAIRS for pair in zip(words, words[1:])))


def _looks_like_secret(value: str, bare: bool) -> bool:
    # Words such as "mypassword" or "not-needed" are documentation, not secrets.
    random_looking = len(value) >= 20 or (
        any(c.isdigit() for c in value) and any(c.isalpha() for c in value))
    return random_looking and not (
        len(value) < 8
        or any(c.isspace() for c in value)
        or value.isdigit()
        or _is_placeholder(value)
        or _ENV_NAME.fullmatch(value)  # names a variable rather than holding a secret
        or "://" in value
        or value.startswith(("/", "./", "../", "~"))
        or (bare and _IDENTIFIER_CHAIN.fullmatch(value))
    )


def _is_relative_path(value: str) -> bool:
    """A path inside the skill, such as ./scripts/run.py or scripts/run.py."""
    if value.startswith(("./", "../", ".\\", "..\\")):
        return True
    if value.startswith(("/", "~")) or "://" in value or "/" not in value:
        return False
    extension = _FILE_WITH_EXTENSION.search(value.rsplit("/", 1)[-1])
    return extension is not None and extension.group() != ".git"


def _is_config_name(words: list[str], kind: FileKind) -> bool:
    if kind is FileKind.DOTENV:
        return True
    return (bool(words) and words[-1] not in _NOT_CONFIG_LAST_WORDS
            and any(w in _CONFIG_WORDS for w in words))


def _looks_like_config(value: str, words: list[str]) -> bool:
    if any(w in _PATH_WORDS for w in words) and not _ABSOLUTE_PATH.match(value):
        return False
    return not (
        len(value) < 3
        or not any(c.isalnum() for c in value)
        or "$" in value  # expanded at runtime
        or _is_placeholder(value)
        or value.startswith(("~", "/dev/"))
        or value.lower() in _TYPE_NAMES
        or value.lower() in _GENERIC_VALUES
        or value.lower() in _PROVIDER_HOSTS
        or _LOCAL_HOST.fullmatch(value)
        or _is_relative_path(value)
    )


def _is_key_position(text: str, match: re.Match[str]) -> bool:
    """Whether a match is a real key rather than words inside a string or a sentence.

    `name = value` counts anywhere, as in `docker run -e TOKEN=...`. An unquoted
    `name: value` only counts where a YAML or object key can start, so prose such as
    "Owner: see below" inside a description does not.
    """
    start = match.start()
    if start and text[start - 1] in "\"'":  # a word inside a string, as in "Email: "
        return False
    if match["q"] or match["sep"] != ":":
        return True
    before = text[text.rfind("\n", 0, start) + 1:start].strip()
    return before == "" or before.endswith(("-", "{", ","))


def detect_assignments(source: SourceFile) -> Iterator[Candidate]:
    """Values assigned to secret-like or configuration-like names.

    Code files only count quoted values, since `token = get_token()` is not a literal.
    """
    for start, end, kind in _assignment_regions(source):
        for match in _ASSIGNMENT.finditer(source.text, start, end):
            if not _is_key_position(source.text, match):
                continue
            group = next(g for g in ("dq", "sq", "bare") if match[g] is not None)
            bare = group == "bare"
            if bare and kind is FileKind.CODE:
                continue
            name, value = match["name"], match[group]
            if value != value.strip():
                continue
            words = _words(name)
            if _is_secret_name(words):
                if not _looks_like_secret(value, bare):
                    continue
                category, rule, confidence = Category.CREDENTIAL, "secret_assignment", 0.8
            elif _is_config_name(words, kind):
                if not _looks_like_config(value, words):
                    continue
                category, rule, confidence = Category.CONFIGURATION, "config_assignment", 0.6
            else:
                continue
            yield Candidate(match.start(group), match.end(group), category, rule, confidence,
                            name=name)


# --- Environment variable references ------------------------------------------

_ENV_REFERENCE = re.compile(
    r"""os\.(?:getenv|environ\.get)\(\s*["'](?P<getenv>[A-Za-z_]\w*)["']"""
    r"""|os\.environ\[\s*["'](?P<environ>[A-Za-z_]\w*)["']\s*\]"""
    r"""|process\.env\.(?P<process>[A-Za-z_]\w*)"""
    r"""|process\.env\[\s*["'](?P<process_item>[A-Za-z_]\w*)["']\s*\]"""
    r"""|(?<![\\$])\$\{?(?P<shell>[A-Z][A-Z0-9_]*[A-Z0-9])(?!\w)""")
# Set by the shell, the OS, CI runners, launchers such as torchrun, or Hermes itself, so
# not configuration a skill author chose.
_BUILTIN_VARIABLES = frozenset({
    "HOME", "PATH", "PWD", "OLDPWD", "USER", "SHELL", "TMPDIR", "TMP", "LANG", "LANGUAGE",
    "LC_ALL", "TERM", "HOSTNAME", "UID", "EUID", "IFS", "RANDOM", "PPID", "LINENO",
    "SECONDS", "REPLY", "OSTYPE", "SHLVL", "PS1", "COLUMNS", "LINES", "BASH_SOURCE",
    "BASH_VERSION", "PIPESTATUS", "EDITOR", "VISUAL", "PAGER", "DISPLAY", "TZ",
    "SSH_AUTH_SOCK", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR",
    "PYTHONPATH", "VIRTUAL_ENV", "CONDA_PREFIX", "CONDA_DEFAULT_ENV", "LD_LIBRARY_PATH",
    "DYLD_LIBRARY_PATH", "CUDA_HOME", "CUDA_VISIBLE_DEVICES", "WORLD_SIZE", "RANK",
    "LOCAL_RANK", "NODE_RANK", "MASTER_ADDR", "MASTER_PORT", "CI", "GITHUB_ACTIONS",
    "GITHUB_WORKSPACE", "GITHUB_OUTPUT", "GITHUB_ENV", "GITHUB_PATH", "GITHUB_STEP_SUMMARY",
    "GITHUB_SHA", "GITHUB_REF", "GITHUB_RUN_ID", "RUNNER_TEMP", "RUNNER_OS",
    "HERMES_SKILL_DIR", "HERMES_HOME",
})


# Shell variables the file sets itself without exporting are script locals.
_SHELL_LOCAL = re.compile(
    r"(?:^|[;&|({]|\b(?:then|do|else))[ \t]*"
    r"(?:(?:local|readonly|declare(?:[ \t]+-\w+)*)[ \t]+)?(?P<assigned>[A-Z][A-Z0-9_]*)="
    r"|\bfor[ \t]+(?P<loop>[A-Z][A-Z0-9_]*)[ \t]+in\b"
    r"|\bread(?:[ \t]+-\w+)*[ \t]+(?P<read>[A-Z][A-Z0-9_]*)",
    re.MULTILINE)
_SHELL_LANGS = frozenset({"bash", "sh", "shell", "zsh", "console", "shell-session"})


def _shell_locals(text: str, start: int, end: int) -> set[str]:
    return {next(v for v in m.groups() if v) for m in _SHELL_LOCAL.finditer(text, start, end)}


def _local_scopes(source: SourceFile) -> tuple[list[int], list[frozenset[str]]]:
    """Where shell locals apply, as scope starts and the names set by each point.

    A script's assignments apply to the whole script. In markdown, one set in a fenced
    block applies to that block and the blocks after it, as when steps are run in order,
    but not to blocks before it.
    """
    text = source.text
    if file_kind(source) is not FileKind.MARKDOWN:
        return [0], [frozenset(_shell_locals(text, 0, len(text)))]
    starts: list[int] = []
    names: list[frozenset[str]] = []
    seen: frozenset[str] = frozenset()
    for fence in _FENCE.finditer(text):
        seen = seen | _shell_locals(text, fence.start("body"), fence.end("body"))
        starts.append(fence.start("body"))
        names.append(seen)
    return starts, names


def _shell_regions(source: SourceFile) -> list[tuple[int, int]]:
    """Spans of the file that are shell code, where quoting rules decide expansion."""
    path = Path(source.path)
    if path.suffix.lower() == ".sh" or (
            not path.suffix and re.match(r"#!.*\b(?:ba|z)?sh\b", source.text)):
        return [(0, len(source.text))]
    if path.suffix.lower() != ".md":
        return []
    return [(f.start("body"), f.end("body")) for f in _FENCE.finditer(source.text)
            if f["lang"].lower() in _SHELL_LANGS]


def _in_single_quotes(text: str, position: int) -> bool:
    """Whether position sits inside a '...' string on its line, where $NAME is literal."""
    quote = None
    for char in text[text.rfind("\n", 0, position) + 1:position]:
        if quote is None and char in "'\"":
            quote = char
        elif char == quote:
            quote = None
    return quote == "'"


def detect_env_references(source: SourceFile) -> Iterator[Candidate]:
    """References to variables by name.

    A $NAME the script, or that block or an earlier one of a markdown file, assigns without
    export is a shell local, so it is not reported, and neither is one inside single
    quotes in shell code, which the shell never expands (ast-grep patterns such as
    'console.log($MSG)' use that syntax).
    """
    scope_starts, scope_locals = _local_scopes(source)
    shell = _shell_regions(source)
    for match in _ENV_REFERENCE.finditer(source.text):
        group = next(g for g, v in match.groupdict().items() if v is not None)
        name = match[group]
        if name in _BUILTIN_VARIABLES:
            continue
        if group == "shell":
            i = bisect.bisect_right(scope_starts, match.start()) - 1
            if i >= 0 and name in scope_locals[i]:
                continue
        if (group == "shell" and any(s <= match.start() < e for s, e in shell)
                and _in_single_quotes(source.text, match.start())):
            continue
        yield Candidate(match.start(group), match.end(group), Category.ENVIRONMENT_VARIABLE,
                        f"env_reference_{group}", 1.0, name=name)


# --- Login files --------------------------------------------------------------
#
# Formats that hold a password without a name = value assignment: a .netrc's `password`
# token, a .pgpass line's last field, and in XML an element, attribute or key/value pair
# named like a secret, or a connection string's Password=. Each is read only in its own
# kind of file.

_NETRC_NAMES = frozenset({".netrc", "_netrc"})
_NETRC_PASSWORD = re.compile(r"(?<!\S)password[ \t]+(?P<secret>\S+)")
# host:port:database:user:password, where \: and \\ are escaped; a # line, indented or
# not, is a comment.
_PGPASS_LINE = re.compile(
    r"^(?![ \t]*#)(?:(?:[^:\\\n]|\\.)*:){4}(?P<secret>(?:[^\\\n]|\\.)+?)\r?$", re.MULTILINE)
# An element's text, as it is or in CDATA: <password>x</password>, <apiKey><![CDATA[x]]>.
_XML_ELEMENT = re.compile(
    r"<(?P<tag>[A-Za-z_][\w.:-]{0,63})(?:\s[^<>]{0,500})?>[ \t]*"
    r"(?:<!\[CDATA\[(?P<cdata>(?:(?!\]\]>)[\s\S]){1,500})\]\]>|(?P<text>[^<>]{1,500}))"
    r"[ \t]*</(?P=tag)\s*>")
_XML_START_TAG = re.compile(r"<[A-Za-z_][\w.:-]{0,63}(?P<attrs>(?:\s[^<>]{0,2000})?)/?>")
_XML_ATTRIBUTE = re.compile(r"(?P<name>[A-Za-z_][\w.:-]{0,63})\s*=\s*"
                            r"(?:\"(?P<dq>[^\"<]{0,2000})\"|'(?P<sq>[^'<]{0,2000})')")
# The attributes that name a setting whose value is in `value`: <add key="ApiKey" value=...>.
_XML_KEY_ATTRS = frozenset({"key", "name", "id"})
# A connection string's password: Server=db;User Id=dana;Password=x;
_CONNECTION_PASSWORD = re.compile(r"(?i)(?<![\w])(?:password|pwd)\s*=\s*(?P<secret>[^;]+)")


def _local(name: str) -> list[str]:
    """The words of an XML name without its namespace prefix (ns:apiKey is api key)."""
    return _words(name.rsplit(":", 1)[-1])


def _xml_secrets(text: str) -> Iterator[tuple[int, int, str, bool]]:
    """(start, end, name, must look random) for each secret-like value in XML text."""
    for m in _XML_ELEMENT.finditer(text):
        group = "cdata" if m["cdata"] is not None else "text"
        if _is_secret_name(_local(m["tag"])):
            yield m.start(group), m.end(group), m["tag"], True
    for tag in _XML_START_TAG.finditer(text):
        attrs = {}
        for a in _XML_ATTRIBUTE.finditer(text, tag.start("attrs"), tag.end("attrs")):
            group = "dq" if a["dq"] is not None else "sq"
            attrs[a["name"].lower()] = (a.start(group), a.end(group), a["name"])
        named = next((text[s:e] for k, (s, e, _) in attrs.items() if k in _XML_KEY_ATTRS), "")
        for key, (s, e, name) in attrs.items():
            if key == "value" and named and _is_secret_name(_local(named)):
                yield s, e, named, True  # <add key="ApiKey" value="...">
            elif key not in _XML_KEY_ATTRS and key != "value" and _is_secret_name(_local(name)):
                yield s, e, name, True  # <connection password="...">
            for c in _CONNECTION_PASSWORD.finditer(text, s, e):
                yield c.start("secret"), c.end("secret"), "password", False


def detect_login_files(source: SourceFile) -> Iterator[Candidate]:
    """Passwords in .netrc, .pgpass and XML files, which hold them without an assignment."""
    path = Path(source.path)
    text = source.text
    if path.name in _NETRC_NAMES:
        found = ((m.start("secret"), m.end("secret"), "netrc_password", "password", False)
                 for m in _NETRC_PASSWORD.finditer(text))
    elif path.name == ".pgpass":
        found = ((m.start("secret"), m.end("secret"), "pgpass_password", "password", False)
                 for m in _PGPASS_LINE.finditer(text))
    elif path.suffix.lower() == ".xml":
        # A name alone is not enough there: <passwordPolicy>strict</...> is a setting, so the
        # value must look random, as for an assignment. A connection string's Password= and
        # the password fields of .netrc and .pgpass are passwords whatever they look like.
        found = ((s, e, "xml_secret", name, random) for s, e, name, random in _xml_secrets(text))
    else:
        return
    seen: set[int] = set()
    for start, end, rule, name, random in found:
        raw = text[start:end]
        value = raw.strip()
        start += len(raw) - len(raw.lstrip())
        if (not value or start in seen or _is_placeholder(value) or value.startswith("${")
                or (random and not _looks_like_secret(value, bare=False))):
            continue
        seen.add(start)
        yield Candidate(start, start + len(value), Category.CREDENTIAL, rule, 1.0, name=name)


# --- Running detectors --------------------------------------------------------

# Earlier detectors win when spans overlap, so the most specific come first.
DETECTORS: list[Detector] = [
    *CREDENTIAL_RULES,
    detect_login_files,
    REPOSITORY_RULE,
    EMAIL_RULE,
    PHONE_RULE,
    *FILE_PATH_RULES,
    *ORGANIZATION_RULES,
    *WORKSPACE_RULES,
    detect_assignments,
    detect_env_references,
]


def _finding_id(file: str, candidate: Candidate) -> str:
    key = f"{file}:{candidate.start}:{candidate.end}:{candidate.rule}"
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def _to_finding(source: SourceFile, candidate: Candidate) -> Finding:
    text = source.text
    line_start = text.rfind("\n", 0, candidate.start) + 1
    if candidate.category is Category.CREDENTIAL:
        value = candidate.prefix + MASK
    else:
        value = text[candidate.start:candidate.end]
    return Finding(
        id=_finding_id(source.path, candidate),
        file=source.path,
        line=text.count("\n", 0, candidate.start) + 1,
        column=candidate.start - line_start + 1,
        start=candidate.start,
        end=candidate.end,
        value=value,
        category=candidate.category,
        rule=candidate.rule,
        confidence=candidate.confidence,
        action=action_for(candidate.category, candidate.confidence),
        name=candidate.name,
    )


_ASSIGNMENT_RULES = frozenset({"secret_assignment", "config_assignment"})


def _first_overlap(spans: list[tuple[int, int]], start: int, end: int) -> int | None:
    """Index of the first of sorted, non-overlapping spans that overlaps [start, end)."""
    i = bisect.bisect_left(spans, (start,))
    if i and spans[i - 1][1] > start:
        return i - 1
    return i if i < len(spans) and spans[i][0] < end else None


def _reserve(spans: list[tuple[int, int]], start: int, end: int) -> None:
    """Add [start, end) to sorted, non-overlapping spans, merging any it touches."""
    i = bisect.bisect_left(spans, (start,))
    if i and spans[i - 1][1] >= start:
        i -= 1
        start = spans[i][0]
    while i < len(spans) and spans[i][0] <= end:
        end = max(end, spans.pop(i)[1])
    spans.insert(i, (start, end))


def detect_file(source: SourceFile, detectors: Iterable[Detector] = DETECTORS) -> list[Finding]:
    return detect_file_with_claims(source, detectors)[0]


def detect_file_with_claims(
    source: SourceFile, detectors: Iterable[Detector] = DETECTORS,
) -> tuple[list[Finding], list[tuple[int, int]]]:
    """detect_file, plus every span the detectors claimed, sorted and merged.

    Claimed spans are the findings and the values rejected as shared or example values,
    such as 555 phone numbers. Extra detectors skip them (see extras.py), so they neither
    repeat a finding nor report a known example value.
    """
    kept: list[Candidate] = []  # sorted by start and never overlapping, like spans
    spans: list[tuple[int, int]] = []
    reserved: list[tuple[int, int]] = []
    for detector in detectors:
        for candidate in detector(source):
            start, end = candidate.start, candidate.end
            if start == end:
                continue
            if candidate.reserved:
                _reserve(reserved, start, end)
                continue
            if (candidate.rule in _ASSIGNMENT_RULES
                    and _first_overlap(reserved, start, end) is not None):
                continue
            clash = _first_overlap(spans, start, end)
            if clash is None:
                i = bisect.bisect_left(spans, (start,))
                spans.insert(i, (start, end))
                kept.insert(i, candidate)
                continue
            # Values already claimed by a specific rule take the name they are assigned to.
            if not candidate.name:
                continue
            for i in range(clash, len(kept)):
                other = kept[i]
                if other.start >= end:
                    break
                if not other.name and start <= other.start and other.end <= end:
                    kept[i] = replace(other, name=candidate.name)
    claimed = list(spans)
    for start, end in reserved:
        _reserve(claimed, start, end)
    return [_to_finding(source, c) for c in kept], claimed


def detect(inventory: Inventory, detectors: Iterable[Detector] = DETECTORS) -> ScanResult:
    detectors = list(detectors)
    findings = [f for source in inventory.files for f in detect_file(source, detectors)]
    return ScanResult(inventory.root, inventory.files, inventory.skipped, findings)


def scan_skill(skill_path: Path | str, **limits: int) -> ScanResult:
    """Inventory a skill and run the deterministic detectors over it."""
    return detect(load_inventory(skill_path, **limits))


def redact(text: str, findings: Iterable[Finding],
           categories: frozenset[Category] = frozenset({Category.CREDENTIAL})) -> str:
    """Text with the spans of the given categories replaced, keeping line numbers aligned.

    Run this before any file content leaves the machine, e.g. for an LLM. Overlapping
    spans become one mask, so no part of a longer span is left showing.
    """
    merged: list[list[int]] = []
    for start, end in sorted((f.start, f.end) for f in findings if f.category in categories):
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    parts, last = [], 0
    for start, end in merged:
        parts.append(text[last:start])
        parts.append(REDACTED + "\n" * text.count("\n", start, end))
        last = end
    parts.append(text[last:])
    return "".join(parts)
