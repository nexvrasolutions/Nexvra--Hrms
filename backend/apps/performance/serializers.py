from django.utils.text import slugify
from rest_framework import serializers

from . import badges
from .models import BadgeCategory


class BadgeCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = BadgeCategory
        fields = ["id", "code", "name", "description", "criteria", "is_active", "updated_at"]
        read_only_fields = ["code", "updated_at"]

    def validate_name(self, value):
        value = value.strip()
        same = BadgeCategory.objects.filter(name__iexact=value)
        if self.instance is not None:
            same = same.exclude(pk=self.instance.pk)
        if same.exists():
            raise serializers.ValidationError("A category with this name already exists.")
        return value

    def validate_criteria(self, value):
        errors = badges.criteria_errors(value)
        if errors:
            raise serializers.ValidationError(errors)
        return value

    def create(self, validated_data):
        base = slugify(validated_data["name"])[:32] or "badge"
        code, n = base, 2
        while BadgeCategory.objects.filter(code=code).exists():
            code, n = f"{base}-{n}", n + 1
        return super().create({**validated_data, "code": code})


class RecalculateSerializer(serializers.Serializer):
    year = serializers.IntegerField(min_value=2000, max_value=2100)
    month = serializers.IntegerField(min_value=1, max_value=12)
    employee = serializers.IntegerField(required=False)
