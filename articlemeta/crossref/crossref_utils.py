# coding: utf-8
import logging
import os
import re

import plumber
import requests
from langdetect import DetectorFactory, LangDetectException, detect

logger = logging.getLogger(__name__)

DetectorFactory.seed = 0

CORE_API_BASE_URL = os.environ.get('CORE_API_BASE_URL', '').rstrip('/')

_ORCID_ID_RE = re.compile(
    r'^(?:https?://orcid\.org/)?'
    r'([0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9Xx])/?$'
)
# Particles that stay with the family name when v10 has no surname subfield.
_SURNAME_PARTICLES = frozenset(('da', 'de', 'do', 'das', 'dos'))


def orcid_id(value):
    """Bare ORCID iD from an id or an orcid.org URL. None when it does not match."""
    if not value:
        return None
    match = _ORCID_ID_RE.match(str(value).strip())
    if not match:
        return None
    orcid = match.group(1)
    if orcid[-1] in 'xX':
        return orcid[:-1] + 'X'
    return orcid


def orcid_url(value):
    """ORCID URL accepted by crossref5.5.0.xsd, from an id or an orcid.org URL."""
    orcid = orcid_id(value)
    if not orcid:
        return None
    return 'https://orcid.org/%s' % orcid


def person_name_parts(given_names, surname):
    """given_name and surname for crossref person_name.

    surname is required and must precede ORCID. When the record has no
    surname, the last token of given_names becomes the surname. A preceding
    Portuguese particle stays with that surname. A single token is surname
    only.
    """
    given = ' '.join(given_names.split()) if isinstance(given_names, str) else ''
    family = ' '.join(surname.split()) if isinstance(surname, str) else ''
    if family or not given:
        return given, family

    parts = given.split(' ')
    if len(parts) == 1:
        return '', parts[0]

    cut = len(parts) - 1
    while cut > 1 and parts[cut - 1].casefold() in _SURNAME_PARTICLES:
        cut -= 1
    if cut == 1 and parts[0].casefold() in _SURNAME_PARTICLES:
        return '', given
    return ' '.join(parts[:cut]), ' '.join(parts[cut:])


def _same_contributor(author, person):
    author_orcid = author.get('orcid')
    person_orcid = person.get('orcid')
    if author_orcid and person_orcid:
        author_id = orcid_id(author_orcid)
        person_id = orcid_id(person_orcid)
        if author_id and person_id:
            return author_id == person_id
        return str(author_orcid).strip() == str(person_orcid).strip()
    author_given, author_surname = person_name_parts(
        author.get('given_names'), author.get('surname'))
    person_given, person_surname = person_name_parts(
        person.get('given_names'), person.get('last_name'))
    return author_surname == person_surname and author_given == person_given


def credit_role_type(role):
    """Lowercase the role, turn spaces into hyphens, and keep the words split by ``-``."""
    if not isinstance(role, str):
        return None
    words = [word for word in role.lower().replace(' ', '-').split('-') if word]
    if not words:
        return None
    return '-'.join(words)


def credit_types_for_author(author, credits):
    types = []
    for credit in credits or []:
        person = credit.get('contrib_person') or {}
        if not _same_contributor(author, person):
            continue
        role_type = credit_role_type(credit.get('role'))
        if role_type and role_type not in types:
            types.append(role_type)
    return types


def fetch_core_credits(pid_v2, base_url=None):
    """Lista paginada de GET /api/v1/credit/?pid=<pid_v2>. None se não houver URL."""
    base_url = CORE_API_BASE_URL if base_url is None else base_url
    base_url = (base_url or '').rstrip('/')
    if not base_url or not pid_v2:
        return None

    url = '%s/api/v1/credit/' % base_url
    params = {'pid': pid_v2}
    credits = []
    seen = set()
    while url and url not in seen:
        seen.add(url)
        response = requests.get(url, params=params, timeout=10)
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, list):
            credits.extend(payload)
            break
        credits.extend(payload.get('results') or [])
        url = payload.get('next')
        params = None
    return credits


def _fetch_credits(pid_v2, base_url=None):
    try:
        return fetch_core_credits(pid_v2, base_url=base_url) or []
    except Exception as exc:
        logger.warning(
            'Failed to fetch CRediT roles for pid_v2 %s: %s', pid_v2, exc)
        return []


def _save_credits(store, pid_v2, credits):
    if not credits:
        return
    try:
        store.save(pid_v2, credits)
    except Exception as exc:
        logger.warning(
            'Failed to store CRediT roles for pid_v2 %s: %s', pid_v2, exc)


def load_article_credits(pid_v2, store, base_url=None):
    """Usa o cache do artigo. Consulta o core só quando ainda não há créditos gravados."""
    if not pid_v2 or store is None:
        return []

    cached = store.get(pid_v2)
    if cached is not None:
        return cached

    credits = _fetch_credits(pid_v2, base_url=base_url)
    _save_credits(store, pid_v2, credits)
    return credits


def journal_issue_exists(data):
    raw, xml = data
    if xml.find('./body/journal/journal_issue') is None:
        raise plumber.UnmetPrecondition()


def original_language_or_none(raw):
    try:
        return raw.original_language()
    except (KeyError, IndexError, TypeError):
        return None


def iter_doi_and_lang(raw):
    """Pares ``(idioma, doi)`` para cada ``journal_article``.

    Usa ``doi_and_lang`` quando houver 1..N DOIs. Sem DOI, devolve um
    único par com o idioma original e ``doi=None`` (fallback de PID).
    """
    items = list(raw.doi_and_lang or [])
    if items:
        return items
    return [(original_language_or_none(raw), None)]


def zip_doi_data(xml, raw):
    nodes = xml.findall('./body/journal//journal_article/doi_data')
    return zip(nodes, iter_doi_and_lang(raw))


def title_doi_lang(raw):
    items = {}

    items[raw.original_language()] = {
        "article_title": raw.original_title(),
        "doi": raw.doi,
        "original": True,
    }
    for lang, article_title in (raw.translated_titles() or {}).items():
        items[lang] = items.get(lang) or {}
        items[lang]["article_title"] = article_title

    for lang, doi in raw.doi_and_lang:
        items[lang] = items.get(lang) or {}
        items[lang]["doi"] = doi

    return items


def _correct_article_title_languages(raw):
    """
    Retorna o idioma original e os títulos com seus idiomas corrigidos.

    Se houver v12 para v40, confia nas etiquetas existentes. Caso contrário,
    usa o idioma detectado no texto de cada título.
    """
    original_lang = raw.original_language()
    raw_titles = {original_lang: raw.original_title()}
    raw_titles.update(raw.translated_titles() or {})
    titles = {
        lang: title.strip()
        for lang, title in raw_titles.items()
        if (title or '').strip()
    }

    if original_lang in titles:
        return {
            "original_language": original_lang,
            "titles": titles,
        }

    corrected_titles = {}
    for lang, title in titles.items():
        corrected_lang = _detect_title_language(title) or lang
        corrected_titles.setdefault(corrected_lang, title)

    return {
        "original_language": original_lang,
        "titles": corrected_titles,
    }


def _detect_title_language(title):
    try:
        return detect(title)
    except LangDetectException:
        return None
