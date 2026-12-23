from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import PlanPushSubscription


@admin.register(PlanPushSubscription)
class PlanPushSubscriptionAdmin(ModelAdmin):
    """Les navigateurs où un membre a activé les notifications. Supprimer une ligne les coupe."""

    list_display = ("user", "user_agent", "is_active", "last_success_at", "failed_count", "created_at")
    list_filter = ("is_active",)
    search_fields = ("user__email", "user__first_name", "user__last_name", "user_agent")
    readonly_fields = ("user", "endpoint", "user_agent", "is_active", "created_at", "last_success_at",
                       "failed_count")
    fields = readonly_fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
