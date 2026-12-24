# coding: utf-8
"""CRediT do artigo: consulta o core e guarda o resultado no articlemeta."""
import logging
import os

import requests

logger = logging.getLogger(__name__)

CORE_API_BASE_URL = os.environ.get('CORE_API_BASE_URL', '').rstrip('/')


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
