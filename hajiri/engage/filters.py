"""django-filter FilterSets of the engage lists. The query is validated first (serializers.py) so a bad value is
refused with the TS message; the FilterSet then narrows the company-scoped queryset."""
from __future__ import annotations

import django_filters

from hajiri.db.models import Suggestion


class SuggestionFilter(django_filters.FilterSet):
    """HR's suggestion box: by status (new, reviewed, answered, archived, or open: new and reviewed)."""
    status = django_filters.ChoiceFilter(choices=[*Suggestion.Status.choices, ('open', 'Open')], method='by_status')

    def by_status(self, qs, name, value):
        if value == 'open':
            return qs.filter(status__in=(Suggestion.Status.NEW, Suggestion.Status.REVIEWED))
        return qs.filter(status=value) if value else qs

    class Meta:
        model = Suggestion
        fields = ['status']
