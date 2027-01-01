"""Time scope for a public original. Never infer a publication date from an index or a PDF filename."""
from datetime import date
import re
import unicodedata


_UNKNOWN = '日期待核'
_YEAR = r'(?<!\d)(?:19|20)\d{2}(?!\d)'
_INTERVAL = re.compile(rf'({_YEAR})\s*年?\s*(?:[-—–~]|至|到|to\b)\s*({_YEAR}|今|现在)', re.I)
_COUNT = re.compile(r'(?:近|过去)\s*([一二两三四五六七八九十\d]{1,3})\s*(?:个\s*)?(?:财|完整)?年'
                    r'|\b(?:past|last)\s+(\d{1,3})\s+(?:fiscal\s+)?years?\b', re.I)
_ANNUAL = re.compile(
    rf'({_YEAR})\s*(?:年?\s*(?:年报|财报|年度(?:审计|财务|业绩)?报告|年度业绩|财年|度报告)|'
    rf'(?:annual|financial|full.year)\s+(?:report|results?|statements?)\b|fiscal year\b)'
    rf'|(?:\bFY|\bfiscal year|\bannual report|\bfull.year results?|报告期[为:：]?)\s*({_YEAR})', re.I)


_RELEASE = re.compile(
    rf'(?P<years>(?:{_YEAR}\s*年?\s*(?:[-—–~]|至|到)\s*)?{_YEAR})\s*年(?:度)?\s*(?:内|所)?(?:发布|公布|披露|刊发)'
    rf'|\bpublished in\s+(?P<year>{_YEAR})', re.I)


def scope_period(question, compact):
    """Keep the role of years when the study brief flattens separate dates into a list."""
    text = unicodedata.normalize('NFKC', question)
    if not _RELEASE.search(text):
        return compact
    dated = [m[0] for m in _RELEASE.finditer(text)]
    annual = [m[0] for m in _ANNUAL.finditer(text)]
    # Copy only recognized calendar phrases, never arbitrary text around them.
    roles = '、'.join(dict.fromkeys(dated + annual))
    if len(roles) <= 90 and set(re.findall(_YEAR, compact)) == set(re.findall(_YEAR, roles)):
        return roles
    return compact


def publication(value):
    """Normalize an explicitly declared calendar day. Invalid declarations are not unknown dates."""
    m = re.fullmatch(r'((?:19|20)\d{2})[-/年](\d{1,2})[-/月](\d{1,2})日?(?:(?:[ T])\d{1,2}:\d\d'
                     r'(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?)?', value.strip())
    if not m:
        raise ValueError('publication date')
    return date(*(int(d) for d in m.groups())).isoformat()


def _count(raw):
    if raw.isdecimal():
        return int(raw)
    digits = '〇一二三四五六七八九'
    raw = raw.replace('两', '二')
    leading, tens, final = raw.partition('十')
    if tens and len(leading) <= 1 and len(final) <= 1:
        return 10 * digits.index(leading or '一') + digits.index(final or '〇')
    return digits.index(raw) if len(raw) == 1 else 0


def requested(target, current):
    """A range is inclusive. A list does not imply intermediate years.
    As with the filing lookup, '近 N 年' means the N prior completed years.
    """
    target = unicodedata.normalize('NFKC', target)
    years = {int(y) for y in re.findall(_YEAR, target)}
    for left, right in _INTERVAL.findall(target):
        end = int(right) if right.isdecimal() else current
        if end < int(left):
            raise ValueError('inverted year interval')
        years.update(range(int(left), end + 1))
    for match in _COUNT.finditer(target):
        n = _count(match[1] or match[2])
        if not 1 <= n <= 100:
            raise ValueError('invalid year count')
        years.update(range(current - n, current))
    return years


def match(published, target, title, excerpt, today):
    """Return (eligible, explicit reporting year or None). Distinguish releases from covered years."""
    day = None if published == _UNKNOWN else date.fromisoformat(published)
    if day and (day.isoformat() != published or day > today):
        return False, None
    years = requested(target, today.year)
    claimed = {int(a or b) for part in (title, excerpt)
               for a, b in _ANNUAL.findall(unicodedata.normalize('NFKC', part))}
    release = bool(re.search(r'(?:年|年度)\s*(?:内|所)?(?:发布|公布|披露|刊发)|\bpublished in\b', target, re.I))
    if len(claimed) > 1:
        return False, None
    period = next(iter(claimed), None)
    if period and (period > today.year or day and day.year not in (period, period + 1)):
        return False, None
    normalized = unicodedata.normalize('NFKC', target)
    releases = [m['years'] or m['year'] for m in _RELEASE.finditer(normalized)]
    if releases:
        allowed = requested('、'.join(releases), today.year)
        reports = {int(a or b) for a, b in _ANNUAL.findall(normalized)}
        return bool(day and day.year in allowed and (not reports or period in reports)), period
    selected = day.year if day else None
    if not release and period:
        selected = period
    if years:
        return selected in years, period
    return selected is None and not release or bool(selected and selected >= today.year - 2), period
