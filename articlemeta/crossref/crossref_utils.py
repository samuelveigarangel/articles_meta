# coding: utf-8
import plumber
from langdetect import DetectorFactory, LangDetectException, detect

DetectorFactory.seed = 0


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
