"""Adresse d'un fichier statique avec un numéro de version.

nginx demande aux navigateurs de garder /static/ pendant 30 jours. Sans
numéro de version, un navigateur garde l'ancienne feuille de style de
l'admin après une mise en ligne, et la page s'affiche sans son design.
Le numéro (empreinte du contenu) change dès que le fichier change.
"""
from __future__ import annotations

import hashlib
from functools import lru_cache

from django.contrib.staticfiles import finders
from django.templatetags.static import static


@lru_cache(maxsize=None)
def _fingerprint(path: str) -> str:
    found = finders.find(path)
    if not found:
        return '0'
    with open(found, 'rb') as handle:
        return hashlib.md5(handle.read(), usedforsecurity=False).hexdigest()[:10]


def versioned_static(path: str) -> str:
    return f'{static(path)}?v={_fingerprint(path)}'


def versioned(path: str):
    """Pour UNFOLD['STYLES'] / ['SCRIPTS'], qui attendent une fonction de la requête."""
    return lambda request: versioned_static(path)
