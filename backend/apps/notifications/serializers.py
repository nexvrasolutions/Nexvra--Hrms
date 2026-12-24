from rest_framework import serializers

from .models import Notification
from .services import link_for


class NotificationSerializer(serializers.ModelSerializer):
    link = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = [
            "id",
            "type",
            "title",
            "message",
            "entity_type",
            "entity_id",
            "link",
            "is_read",
            "read_at",
            "created_at",
        ]
        read_only_fields = fields

    def get_link(self, notification):
        return link_for(notification)


class PushKeysSerializer(serializers.Serializer):
    p256dh = serializers.CharField(max_length=200)
    auth = serializers.CharField(max_length=100)


class PushSubscriptionSerializer(serializers.Serializer):
    """The shape `PushSubscription.toJSON()` produces in the browser."""

    endpoint = serializers.CharField(max_length=600)
    keys = PushKeysSerializer()

    def validate_endpoint(self, value):
        from . import push

        if not push.endpoint_allowed(value):
            raise serializers.ValidationError("This push endpoint is not supported.")
        return value


class NotificationPreferenceSerializer(serializers.Serializer):
    push_enabled = serializers.BooleanField(required=False)
    muted_types = serializers.ListField(
        child=serializers.ChoiceField(choices=Notification.Type.choices), required=False
    )

    def validate_muted_types(self, value):
        from . import push

        # Security notifications cannot be muted, whatever the client sends.
        return sorted({item for item in value if item not in push.ALWAYS_PUSHED})
