"""Journal des appels faits par Claude à travers le connecteur LTL TV."""
from django.conf import settings
from django.db import models


class McpCall(models.Model):
    created_at = models.DateTimeField('date', auto_now_add=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name='compte', on_delete=models.CASCADE,
                             related_name='mcp_calls')
    tool = models.CharField('outil', max_length=60, db_index=True)
    arguments = models.JSONField('paramètres', default=dict, blank=True)
    ok = models.BooleanField('réussi', default=True)
    error = models.CharField('erreur', max_length=300, blank=True, default='')
    duration_ms = models.PositiveIntegerField('durée (ms)', default=0)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'appel de Claude'
        verbose_name_plural = 'journal des appels de Claude'

    def __str__(self):
        return f'{self.tool} · {self.created_at:%d/%m/%Y %H:%M}'
