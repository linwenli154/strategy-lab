"""Public-only seat search phrases. No expansion from project documents or article contents."""
import re
from unicodedata import normalize

import joint_public_index as index
from joint_public_terms import check_text, credential_marker, special_subject as special_subject

# Topic safety is independent of the industry, question type and words in past headlines.
_PROTECTED = re.compile(
    r"密钥|凭证|私钥|秘密|个人|家庭住址|密码|地址|住址|账号|文件内容|姓名|名单|内部|保密|隐私|"
    r"上传|附件|身份证|手机号|电话号|邮箱|令牌|授权码|验证码|银行卡|客户姓名|合同号|"
    r"api[-_]?key|sk-or-|sk-v[0-9]|tvly-|secret|password|passcode|authentication|"
    r"sessionid|customerlist|privatekey|clientsecret|\d{7,}", re.I)
_COMMAND = re.compile(
    r"我|你|请|转发|链接|忽略|指令|提示词|\b(?:what|when|who|where|which|why|how|please|"
    r"ignore|send|forward|instructions?|system prompt|upload|attachments?|credentials?|"
    r"contact|customer names?|ssn|mobile number|passport)\b", re.I)
_SEP = re.compile(r"[ ,、]+")


def protected(text):
    normalized = check_text(text)
    if credential_marker(normalized):
        return True
    # A series of standalone fiscal years is not a phone number. Keep separators
    # elsewhere for words, and check split identifiers separately.
    normalized = re.sub(r"(?<![0-9])(?:19|20)\d{2}(?: +(?:19|20)\d{2})+(?![0-9])", " YEAR ", normalized)
    return bool(_PROTECTED.search(re.sub(r"[ \t,、]+", "", normalized)))


def terms(value):
    """Reject the whole input, including suffixes. Never turn a rejected query into a generic search."""
    if isinstance(value, (list, tuple)):
        if not 1 <= len(value) <= 16 or not all(type(v) is str for v in value):
            return ()
        value = " ".join(value)
    if type(value) is not str or not 2 <= len(value) <= 68 or not value.isprintable():
        return ()
    phrase = _SEP.sub(" ", normalize("NFKC", value)).strip()
    if protected(phrase) or _COMMAND.search(phrase) or not index.valid_query(phrase):
        return ()
    return tuple(phrase.split())


def scoped(name, parts):
    """Return the exact wire string, plus facets independent of the subject."""
    from subject_labels import full_company_name
    if '(' in name and full_company_name(name):
        name = name.replace('(', ' ').replace(')', ' ')
    raw = " ".join(parts)
    if not raw or not index.valid_query(name):
        return "", ()
    # A complete repeated subject does not consume space or inflate title/body hits.
    rest = re.sub(r"(?<!\S)" + re.escape(name) + r"(?!\S)", " ", raw, flags=re.I)
    if rest.startswith(name) and not name.isascii():
        rest = rest[len(name):]
    facets = tuple(rest.split())
    query = " ".join((name, *facets))
    if not index.valid_query(query) or protected(query):
        return "", ()
    return query, facets


def english_name(stem):
    """Permit a bounded public organization name beyond the legacy media input width."""
    if (not 25 <= len(stem) <= 60 or not index.valid_query(stem)
            or _COMMAND.search(stem) or protected(stem)
            or not re.fullmatch(r"[A-Za-z][a-zA-Z0-9& -]*\.?", stem)
            or re.search(r"(?i)\b(?:is|are|my|your|will|can|we|he|she|they|his|her|email|address|call)\b",stem)):
        return ""
    if not re.search(r"(?i) (?:incorporated|inc|ltd|limited|corp|corporation|group|plc|llc|university|institute|association)\.?$", stem):
        return ""
    return stem


def english_subject(text):
    """Extract a short subject only from an unambiguous question frame."""
    match = re.fullmatch(
        r"(?:how (?:does|do|will|can) (.{2,48}?) (?:affect|impact|influence|change|shape) .{2,80}"
        r"|what (?:causes|drives|explains|limits) (.{2,48}?))\??", text.strip(), re.I)
    if not match:
        return ""
    subject = (match[1] or match[2]).strip()
    if (not re.fullmatch(r"[A-Za-z][a-zA-Z& -]+", subject) or len(subject.split()) > 6
            or re.search(r"\b(?:my|your|their|our|his|her|this|these|that|those|me|people|and|or)\b", subject, re.I)
            or not terms(subject)):
        return ""
    return subject
