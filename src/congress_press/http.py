"""Polite HTTP: one shared session, per-host delay, robots.txt honoured, every failure returned not raised."""
import threading, time, urllib.robotparser
from urllib.parse import urlsplit
import requests

UA = "congress-press-releases/0.1 (public-records research; https://github.com/abigailhaddad/congress-press-releases)"
_s = requests.Session()
_s.headers.update({"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5"})
_lock = threading.Lock()
_last: dict[str, float] = {}
_robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
MIN_DELAY = 1.0  # seconds between requests to one host
FAMILY_DELAY = {"house.gov": 1.2}  # seconds between ANY two requests to the family: house.gov sits behind one Akamai edge
_fam_last: dict[str, float] = {}
_cool_until: dict[str, float] = {}  # family -> epoch seconds; set when the edge starts refusing us
COOLDOWN = 300
MAX_COOLDOWNS = 3


def _family(host):
    h = host.lower().split(":")[0]
    return ".".join(h.split(".")[-2:])


class Result:
    def __init__(self, url, status=None, text="", final_url=None, error=None, blocked_by=None):
        self.url, self.status, self.text, self.final_url, self.error, self.blocked_by = url, status, text, final_url or url, error, blocked_by

    @property
    def ok(self):
        return self.status == 200 and not self.error and not self.blocked_by


def _wall(r):
    """Detect a bot wall served with 200 or 403."""
    t = r.text[:4000].lower()
    if r.headers.get("cf-mitigated") == "challenge" or "just a moment" in t or "attention required" in t and "cloudflare" in t:
        return "cloudflare_challenge"
    if "access denied" in t and ("akamai" in t or "edgesuite" in t or "reference #" in t):
        return "akamai_denied"
    return None


def robots_ok(url):
    p = urlsplit(url)
    host = f"{p.scheme}://{p.netloc}"
    if host not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = _s.get(host + "/robots.txt", timeout=15)
            if r.status_code == 200 and "<html" not in r.text[:200].lower():
                rp.parse(r.text.splitlines())
            else:
                rp = None  # no usable robots.txt = no restrictions
        except Exception:
            rp = None
        _robots[host] = rp
    rp = _robots[host]
    return True if rp is None else rp.can_fetch(UA, url)


def get(url, timeout=30, retries=2, check_robots=True, wait_out_wall=True) -> Result:
    host = urlsplit(url).netloc
    if check_robots and not robots_ok(url):
        return Result(url, blocked_by="robots_txt")
    err = None
    fam = _family(host)
    if fam not in FAMILY_DELAY:
        fam = host  # only house.gov shares one edge; elsewhere a refusal is per host
    cooldowns = 0
    a = -1
    while a < retries:
        a += 1
        with _lock:
            now = time.time()
            wait = max(_last.get(host, 0) + MIN_DELAY - now, _cool_until.get(fam, 0) - now)
            if fam in FAMILY_DELAY:
                wait = max(wait, _fam_last.get(fam, 0) + FAMILY_DELAY[fam] - now)
            _last[host] = now + max(wait, 0)
            _fam_last[fam] = now + max(wait, 0)
        if wait > 0:
            time.sleep(wait)
        try:
            r = _s.get(url, timeout=timeout)
            w = _wall(r)
            if w == "akamai_denied" and not wait_out_wall:
                with _lock:
                    _cool_until[fam] = max(_cool_until.get(fam, 0), time.time() + COOLDOWN)
            elif w == "akamai_denied" and cooldowns < MAX_COOLDOWNS:
                # the edge is refusing us: stop everything to that family for a while rather than keep hitting it
                cooldowns += 1
                with _lock:
                    _cool_until[fam] = max(_cool_until.get(fam, 0), time.time() + COOLDOWN)
                a -= 1
                continue
            if r.status_code in (429, 503) and a < retries:
                time.sleep(5 * (a + 1)); continue
            if r.encoding is None or r.encoding.lower() == "iso-8859-1":
                r.encoding = r.apparent_encoding or "utf-8"
            return Result(url, r.status_code, r.text, r.url, blocked_by=w)
        except requests.RequestException as e:
            err = f"{type(e).__name__}: {str(e)[:150]}"
            time.sleep(2)
    return Result(url, error=err)
