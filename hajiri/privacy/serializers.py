from rest_framework import serializers

from .retention import BY_KEY

CATEGORY_KEYS = tuple(BY_KEY)


class SignOffIn(serializers.Serializer):
    reviewId = serializers.UUIDField()
    categories = serializers.ListField(child=serializers.ChoiceField(CATEGORY_KEYS), min_length=1, max_length=len(CATEGORY_KEYS))
    note = serializers.CharField(min_length=10, max_length=1000, help_text='What was checked, e.g. the counts against the HR files.')


class DisableIn(serializers.Serializer):
    categories = serializers.ListField(child=serializers.ChoiceField(CATEGORY_KEYS), min_length=1, max_length=len(CATEGORY_KEYS))
