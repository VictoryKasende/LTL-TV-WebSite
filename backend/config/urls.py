from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from drf_spectacular.views import (
    SpectacularAPIView, SpectacularSwaggerView, SpectacularRedocView,
)

from apps.accounts.views import (
    ThrottledTokenObtainPairView,
    ThrottledTokenRefreshView,
    ThrottledTokenVerifyView,
)
from apps.dashboard.views import admin_guide_view, dashboard_blocks_view
from apps.planning import views as planning_views

api_v1_patterns = [
    path('auth/token/',         ThrottledTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('auth/token/refresh/', ThrottledTokenRefreshView.as_view(),    name='token_refresh'),
    path('auth/token/verify/',  ThrottledTokenVerifyView.as_view(),     name='token_verify'),
    path('accounts/',    include('apps.accounts.urls')),
    path('emissions/',   include('apps.emissions.urls')),
    path('banners/',     include('apps.banners.urls')),
    path('programmes/',  include('apps.programmes.urls')),
    path('temoignages/', include('apps.temoignages.urls')),
    path('articles/',    include('apps.articles.urls')),
    path('contacts/',    include('apps.contacts.urls')),
    path('notifications/', include('apps.notifications.urls')),
    path('about/',          include('apps.about.urls')),
    path('dashboard/',     include('apps.dashboard.urls')),
    path('announcements/', include('apps.announcements.urls')),
    path('events/',        include('apps.events.urls')),
]

# Titre de la page d'accueil de l'admin (au lieu de « Site d'administration »).
admin.site.index_title = 'Tableau de bord'

urlpatterns = [
    # Connecteur Claude (MCP) : /mcp, /o/… et /.well-known/oauth-…
    path('', include('apps.mcp_server.urls')),
    path('admin/guide/', admin_guide_view, name='admin-guide'),
    path('admin/tableau-de-bord/blocs/', dashboard_blocks_view, name='admin-dashboard-blocks'),
    # CKEditor image uploads — under /admin/ because nginx only forwards
    # /admin/ and /api/ to Django in production.
    path('admin/ckeditor5/', include('django_ckeditor_5.urls')),
    path('admin/', admin.site.urls),
    path('api/v1/', include(api_v1_patterns)),

    # OpenAPI schema + interactive docs
    path('api/schema/',        SpectacularAPIView.as_view(),                          name='schema'),
    path('api/docs/',          SpectacularSwaggerView.as_view(url_name='schema'),     name='swagger-ui'),
    path('api/redoc/',         SpectacularRedocView.as_view(url_name='schema'),       name='redoc'),

    # LTL Plan, the team's planning app (apps.planning). Paths are fixed by
    # the installed apps: in production they're served on their own host
    # (plan-api.ltltv.com, see nginx.conf), not on ltltv.com.
    path('', planning_views.health),
    path('v1/push/', include('apps.planning_push.urls')),
    path('v1/', include('apps.planning.urls')),
    # Calendars (.ics): secret addresses, no sign-in, for Google Agenda,
    # Apple Calendrier, Outlook…
    path('calendar/<uuid:token>.ics', planning_views.calendar_feed),
    path('calendar/<uuid:token>/events/<uuid:pk>.ics', planning_views.calendar_event),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
