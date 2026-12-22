# coding: utf-8
import logging
import os

import plumber
import requests
from langdetect import DetectorFactory, LangDetectException, detect

logger = logging.getLogger(__name__)

DetectorFactory.seed = 0

CORE_API_BASE_URL = os.environ.get('CORE_API_BASE_URL', '').rstrip('/')


def _same_contributor(author, person):
    author_orcid = author.get('orcid')
    person_orcid = person.get('orcid')
    if author_orcid and person_orcid:
        return author_orcid == person_orcid
    return (
        author.get('surname') == person.get('last_name')
        and author.get('given_names') == person.get('given_names')
    )


def credit_types_for_author(author, credits):
    types = []
    for credit in credits or []:
        person = credit.get('contrib_person') or {}
        if not _same_contributor(author, person):
            continue
        role_type = credit.get('role')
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


def load_article_credits(pid_v2, store, base_url=None):
    """Usa o Mongo do artigo. Só consulta o core quando o pid ainda não foi gravado."""
    if not pid_v2 or store is None:
        return []

    cached = store.get(pid_v2)
    if cached is not None:
        return cached

    try:
        fetched = fetch_core_credits(pid_v2, base_url=base_url)
    except Exception as exc:
        logger.warning(
            'Failed to fetch CRediT roles for pid_v2 %s: %s', pid_v2, exc)
        return []

    if fetched is None:
        return []

    try:
        store.save(pid_v2, fetched)
    except Exception as exc:
        logger.warning(
            'Failed to store CRediT roles for pid_v2 %s: %s', pid_v2, exc)
    return fetched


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
