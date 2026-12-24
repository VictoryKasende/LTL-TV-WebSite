"""Administration du connecteur Claude : journal des appels et accès autorisés.

Les modèles de django-oauth-toolkit sont réinscrits avec le thème de l'admin ;
supprimer un accès autorisé (jeton) le retire immédiatement à Claude.
"""
from django.contrib import admin
from oauth2_provider.models import (
    get_access_token_model, get_application_model, get_grant_model, get_id_token_model,
    get_refresh_token_model,
)
from unfold.admin import ModelAdmin

from .models import McpCall

AccessToken = get_access_token_model()
Application = get_application_model()

for model in (AccessToken, Application, get_grant_model(), get_refresh_token_model(), get_id_token_model()):
    try:
        admin.site.unregister(model)
    except admin.sites.NotRegistered:
        pass


@admin.register(McpCall)
class McpCallAdmin(ModelAdmin):
    list_display = ('created_at', 'user', 'tool', 'ok', 'duration_ms', 'error')
    list_filter = ('ok', 'tool')
    search_fields = ('user__email', 'user__first_name', 'user__last_name', 'tool')
    date_hierarchy = 'created_at'
    readonly_fields = [f.name for f in McpCall._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(AccessToken)
class ClaudeAccessAdmin(ModelAdmin):
    list_display = ('user', 'application', 'scope', 'created', 'expires')
    list_filter = ('application',)
    search_fields = ('user__email', 'user__first_name', 'user__last_name')
    readonly_fields = ('user', 'application', 'scope', 'created', 'expires')
    fields = readonly_fields
    ordering = ('-created',)

    def has_add_permission(self, request):
        return False


@admin.register(Application)
class ClaudeApplicationAdmin(ModelAdmin):
    list_display = ('name', 'client_type', 'created')
    search_fields = ('name',)
    readonly_fields = ('name', 'client_id', 'client_type', 'authorization_grant_type', 'redirect_uris', 'created')
    fields = readonly_fields
    ordering = ('-created',)

    def has_add_permission(self, request):
        return False
