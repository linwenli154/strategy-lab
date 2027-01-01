"""Recognize bounded public terms only for validation. Never publish the substituted text."""
import re
from unicodedata import normalize


# Do not match the prefix of a credential, path, dotted identifier or header.
_START = r'(?<![A-Za-z0-9_./+=:\\-])'
_END = r"""(?=$|[\s,;!?，。；！？、（）)」』”’》】\u3400-\u9fff]|\.(?:\s|$)|["'](?=$|[\s,}\]]))"""
_BOND = re.compile(_START + r'bearer +bonds?' + _END, re.I | re.ASCII)
_BEARER_FIELD = re.compile(_BOND.pattern + r'|(?P<credential>bearer\s+\S+)', re.I)
_HEADER = re.compile(r'(?i)authorization|authentication|api[-_ ]?key|(?:access|refresh)[-_ ]?token|password|'
                     r"""\b(?:auth|token|key)["']?\s*[:=：]|credential|secret|密钥|凭据|令牌|密码""")
_SPLIT_CREDENTIAL = re.compile(r'(?i)(?<![a-z0-9])(?:s[ \t]*k[ \t]*-|b *e *a *r *e *r(?=\s|$))')
# A public compound must have the exact uppercase initialism and a single
# title-case noun with a recognizable suffix. No digits or nested hyphens.
_COMPOUND = re.compile(_START + r'(?:[A-Z]{2,5}-[A-Z][a-z]{2,14}(?:tion|ics|ment|logy|ware)|'
                       r'(?i:risk-management))' + _END)
_SECTOR = re.compile(r'内部收益率|个人护理(?=市场|行业|用品|消费|产业|品牌|产品|[\s，。？]|$)|'
                     + _START + r'(?i:private equity|internal rate of return)' + _END)
_SCOPE = re.compile(_START + r'(?i:scope) +[123](?:/[123]){1,2}' + _END)
_DIMENSION = re.compile(_START + r'[0-9]{1,2}\.[0-9]{1,2}[Dd]' + _END)
_GLOSS = re.compile(_START + r'([A-Z]{2,8}) +\(([A-Za-z]{1,20}(?: +[A-Za-z]{1,20}){1,5})\)' + _END)


def glossary(value):
    """An expanded acronym must agree with its initials, e.g. IRR or NDR."""
    match = _GLOSS.fullmatch(value)
    if not match:
        return False
    words = match[2].lower().split()
    return any(match[1] == ''.join(w[0].upper() for w in words if w not in omit)
               for omit in ((), ('and', 'of', 'on', 'the', 'for', 'to')))


def redact_bearer(text):
    if 'bearer' not in text.lower():
        return text
    if _HEADER.search(text):
        return re.sub(r'(?i)bearer\s+\S+', 'Bearer [密钥已移除]', text)
    # Consume a recognized noun only, not the rest of a compact JSON record.
    return _BEARER_FIELD.sub(lambda m: 'Bearer [密钥已移除]' if m['credential'] else m[0], text)


def check_text(value):
    """Exclude only recognized public words from substring-based privacy checks."""
    text = normalize('NFKC', value)
    if not _HEADER.search(text):
        text = _BOND.sub('bond', text)
        # Retain the noun for every other safety check.
        text = _COMPOUND.sub(lambda m: re.sub('sk-', 'sk ', m[0], flags=re.I), text)
    text = _SECTOR.sub('sector', text)
    return _SCOPE.sub(lambda m: m[0].replace('/', ' '), text)


def credential_marker(checked):
    """Check the validation view for a raw or whitespace-obfuscated prefix."""
    return bool(_SPLIT_CREDENTIAL.search(checked))


def check_syntax(value):
    """Keep the original query intact. Only these forms can use punctuation."""
    text = _DIMENSION.sub(lambda m: m[0].replace('.', ' '), value)
    return _GLOSS.sub(lambda m: m[0].replace('(', ' ').replace(')', ' ') if glossary(m[0]) else m[0], text)


def special_subject(stem):
    """Recognize a whole professional label, not free prose beginning with one."""
    return bool(_BOND.fullmatch(stem) or _COMPOUND.fullmatch(stem) or _SECTOR.fullmatch(stem)
                or glossary(stem) or re.fullmatch(
                    r'(?:[0-9]{1,2}\.[0-9]{1,2}[Dd]|(?i:scope) +[123](?:/[123]){1,2})'
                    r'(?: *[\u3400-\u9fff]{2,6})?', stem))
