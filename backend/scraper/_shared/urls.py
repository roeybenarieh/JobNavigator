"""URL helpers shared across scrapers: host matching, path matching, tracking-param cleaning. host_matches uses strict hostname parsing (not substring) to resist lookalike-domain attacks."""
import logging
from urllib.parse import parse_qs, unquote_plus, urlencode, urlparse, urlsplit, urlunparse, urlunsplit

logger = logging.getLogger("jobnavigator.scraper.urls")


def _get_url_tracking_params():
    from backend.scraper._shared.dedup import _get_tracking_params
    return _get_tracking_params()


def _clean_application_url(url: str) -> str:
    """Strip referral/tracking params from application URLs, preserving functional params like gh_jid."""
    if not url:
        return url
    parsed = urlparse(url)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    cleaned = {k: v for k, v in qs.items() if k.lower() not in _get_url_tracking_params()}
    new_query = urlencode(cleaned, doseq=True)
    return urlunparse(parsed._replace(query=new_query))


def host_matches(url: str, *domains: str) -> bool:
    """True if URL's hostname equals or is a subdomain of any given domain; strict comparison avoids a lookalike domain (e.g. "evil-metacareers.com") matching."""
    if not url:
        return False
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    if not host:
        return False
    for raw in domains:
        d = (raw or "").lower().strip().rstrip("/")
        if not d:
            continue
        if host == d or host.endswith("." + d):
            return True
    return False


def path_contains(url: str, *needles: str) -> bool:
    """True if URL's path contains any of the given needles (case-insensitive)."""
    if not url:
        return False
    try:
        path = (urlparse(url).path or "").lower()
    except Exception:
        return False
    return any(n.lower() in path for n in needles if n)


# Source tags: the parameter a board, referral tool or ad platform adds to a link to say where the
# click came from. (tag, hosts it applies on or None for every host, parameter names). The tag is
# what the dashboard hands the Navigator extension, which clears that applicant system's cookies
# before the job opens (extension/lib/ats_cookies.js).
_SOURCE_TAGS = (
    ("comeet", None, frozenset({"coref"})),
    ("comeet", ("comeet.com", "comeet.co"), frozenset({"t"})),
    ("greenhouse", None, frozenset({"gh_src"})),
    ("lever", None, frozenset({"lever-source", "lever-source[]", "lever-origin"})),
    ("workday", ("myworkdayjobs.com", "myworkdaysite.com"), frozenset({"source"})),
    ("recruitee", ("recruitee.com",), frozenset({"source"})),
    ("icims", ("icims.com",), frozenset({"iis", "iisn"})),
    ("linkedin", ("linkedin.com",), frozenset({"trk", "trackingid", "refid"})),
    ("indeed", ("indeed.com",), frozenset({"from", "vjs", "advn"})),
)
# Tracking that no single board owns: ad clicks, newsletters and referrers.
_TRACKING_ANYWHERE = frozenset({
    "ref", "referrer", "referral", "gclid", "fbclid", "msclkid", "dclid", "yclid", "twclid",
    "ttclid", "igshid", "mc_cid", "mc_eid", "_hsenc", "_hsmi", "mkt_tok",
})


def _query_parts(url):
    """(SplitResult, query segments) for an http(s) URL that has a query; otherwise None."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.query:
        return None
    return parts, parts.query.split("&")


def _segment_key(segment: str) -> str:
    return unquote_plus(segment.split("=", 1)[0]).lower()


def clean_outbound_url(url: str | None) -> str | None:
    """`url` without the parameters that say where the candidate came from: a board's source tag,
    a referral, an ad click. Everything else is kept byte for byte (the posting id, the functional
    parameters, their order and encoding, the fragment). Non-http(s) links pass through unchanged.
    The stored Job.url keeps them: it is the dedup identity."""
    found = _query_parts(url) if url else None
    if found is None:
        return url
    parts, segments = found
    drop = set(_TRACKING_ANYWHERE)
    for _tag, hosts, names in _SOURCE_TAGS:
        if hosts is None or host_matches(url, *hosts):
            drop |= names
    kept = []
    for segment in segments:
        key = _segment_key(segment)
        if not (key.startswith("utm_") or key in drop):
            kept.append(segment)
    if len(kept) == len(segments):
        return url
    return urlunsplit(parts._replace(query="&".join(kept)))


def outbound_tracking(url: str | None) -> list[str]:
    """The source tags whose parameter `url` carries (`comeet`, `workday`, ...), in table order."""
    found = _query_parts(url) if url else None
    if found is None:
        return []
    keys = {_segment_key(segment) for segment in found[1]}
    tags: list[str] = []
    for tag, hosts, names in _SOURCE_TAGS:
        if tag in tags or not (names & keys):
            continue
        if hosts is None or host_matches(url, *hosts):
            tags.append(tag)
    return tags



_REFERRAL_NAMES = frozenset({"coref", "referral", "referrer"})


def _query_keys(url: str | None) -> list[str]:
    found = _query_parts(url) if url else None
    return [] if found is None else [_segment_key(segment) for segment in found[1]]


def referral_params(url: str | None) -> list[str]:
    """The parameters that say `url` is a referral: a name that means one (Comeet's `coref`,
    `referral`, `referrer`), or any parameter whose value says so (`utm_source=employee_referral`).
    A link that only names its board, ad or campaign is not a referral."""
    found = _query_parts(url) if url else None
    if found is None:
        return []
    names = []
    for segment in found[1]:
        key = _segment_key(segment)
        value = unquote_plus(segment.split("=", 1)[1]).lower() if "=" in segment else ""
        if key in _REFERRAL_NAMES or "referr" in value:
            names.append(key)
    return list(dict.fromkeys(names))


def _route(key: str, link: str, stored: str) -> dict:
    kept = _query_keys(link)
    removed = [name for name in dict.fromkeys(_query_keys(stored)) if name not in kept]
    referral = [name for name in removed if name in referral_params(stored)]
    return {"key": key, "url": link, "removes": removed, "referral": referral,
            "strips_referral": bool(referral), "default": False}


def outbound_routes(url: str | None, apply_url: str | None = None) -> dict:
    """The links a job's Open button can take, and the one it takes by default.

    `url` is the link the job came in on (a board's, a referral, the employer's own page);
    `apply_url` is the employer's posting when posting_links verified it. The default is the
    cleaned employer page, or the cleaned link, except that a referral opens as saved: a referral is
    never stripped unless the candidate chooses an option that strips it. `strips_referral` says
    choosing an option removes a referral, so the app warns first."""
    options = []
    if apply_url:
        employer = apply_url if referral_params(apply_url) else clean_outbound_url(apply_url)
        options.append(_route("employer", employer, apply_url))
    tagged = False
    if url:
        cleaned = clean_outbound_url(url)
        tagged = cleaned != url
        if tagged:
            options.append(_route("saved", url, url))
        options.append(_route("cleaned" if tagged else "saved", cleaned, url))
    # Switching to another posting URL can also lose the referral, even when
    # that URL itself contains no parameters to strip.
    for original in (url, apply_url):
        original_referral = referral_params(original)
        if not original_referral:
            continue
        for option in options:
            if option["url"] != original:
                option["referral"] = list(dict.fromkeys(option["referral"] + original_referral))
                option["strips_referral"] = True
    if url and referral_params(url):
        chosen = "saved"
    elif apply_url:
        chosen = "employer"
    else:
        chosen = "cleaned" if tagged else "saved"
    for option in options:
        option["default"] = option["key"] == chosen
    link = next((option["url"] for option in options if option["default"]), None)
    return {"link": link, "options": options}
