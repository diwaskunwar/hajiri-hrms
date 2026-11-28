"""A person's own preferences, kept per account so they follow the person to any device.

* appearance: the theme (one of the app's colour themes), light / dark / follow the device, how roomy the screens are,
  text size, how much things move, and whether panels use the frosted-glass look.
* nav: menu entries the person hid, the shortcuts they pinned to the top, and the order of the menu sections.

Nothing here changes what a person may see: hiding a menu entry only tidies their own menu (the page still opens from
search or a link), and the server keeps checking access on every request.
"""
from __future__ import annotations

from django.db import transaction
from django.db.models.functions import Now
from rest_framework import serializers

from hajiri.core.validation import validate
from hajiri.db.models import UserPreference

THEMES = ('sage', 'indigo', 'graphite', 'ocean', 'coral', 'rhododendron', 'classic', 'carbon', 'contrast')
# Themes that were retired, and the closest one now.
RENAMED = {'lavender': 'indigo', 'earth': 'coral'}


class AppearanceIn(serializers.Serializer):
    theme = serializers.ChoiceField(THEMES, default='sage')
    scheme = serializers.ChoiceField(('light', 'dark', 'auto'), default='light')
    density = serializers.ChoiceField(('comfortable', 'compact'), default='comfortable')
    textSize = serializers.ChoiceField(('normal', 'large', 'larger'), default='normal')
    motion = serializers.ChoiceField(('full', 'calm', 'off'), default='full')
    glass = serializers.BooleanField(default=True)


_PATH_RE = r'^/[A-Za-z0-9/_:\-]{0,119}$'


def _path():
    # A fresh field each time: DRF does not allow one field instance as the child of two lists.
    return serializers.RegexField(_PATH_RE)


class NavIn(serializers.Serializer):
    hidden = serializers.ListField(child=_path(), max_length=300, default=list)
    pinned = serializers.ListField(child=_path(), max_length=12, default=list)
    sectionOrder = serializers.ListField(child=serializers.RegexField(r'^[a-z0-9_-]{1,40}$'), max_length=40, default=list)


SCHEMAS = {'appearance': AppearanceIn, 'nav': NavIn}


def _clean(key: str, body) -> dict:
    v = dict(validate(SCHEMAS[key], body or {}))
    for k in ('hidden', 'pinned', 'sectionOrder'):
        if k in v:
            v[k] = list(dict.fromkeys(v[k]))   # no repeats, order kept
    return v


def _stored_clean(key: str, value) -> dict:
    """A saved value as it reads today: a retired theme becomes its successor; anything else that no longer fits falls
    back to the default, so an old saved value never stops the app from loading."""
    if key == 'appearance' and isinstance(value, dict) and value.get('theme') in RENAMED:
        value = {**value, 'theme': RENAMED[value['theme']]}
    try:
        return _clean(key, value)
    except Exception:  # noqa: BLE001 - validation of an old shape
        return _clean(key, None)


def get_all(user_id: str) -> dict:
    """Every preference of this person, with the defaults filled in for keys never saved."""
    stored = dict(UserPreference.objects.filter(user_id=user_id).values_list('key', 'value'))
    return {k: _stored_clean(k, stored.get(k)) for k in SCHEMAS}


def put(user_id: str, key: str, body) -> dict:
    value = _clean(key, body)
    with transaction.atomic():
        n = UserPreference.objects.filter(user_id=user_id, key=key).update(value=value, updated_at=Now())
        if not n:
            UserPreference.objects.create(user_id=user_id, key=key, value=value)
    return value


def reset(user_id: str, key: str) -> dict:
    UserPreference.objects.filter(user_id=user_id, key=key).delete()
    return _clean(key, None)
