# Generated manually for audited checkpoint supersession (Refs #81)

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('portfolios', '0006_checkpoint_account_opening_and_evidence_counterpart'),
    ]

    operations = [
        migrations.AddField(
            model_name='contributioncoveragecheckpoint',
            name='correction_reason',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='contributioncoveragecheckpoint',
            name='superseded_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='contributioncoveragecheckpoint',
            name='superseded_by',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='superseded_predecessor',
                to='portfolios.contributioncoveragecheckpoint',
            ),
        ),
        migrations.AddField(
            model_name='contributioncoveragecheckpoint',
            name='superseded_by_user',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='superseded_contribution_checkpoints',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='contributioncoveragecheckpoint',
            name='supersedes',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='successor_checkpoints',
                to='portfolios.contributioncoveragecheckpoint',
            ),
        ),
        migrations.AddIndex(
            model_name='contributioncoveragecheckpoint',
            index=models.Index(fields=['user', 'scope_kind', 'superseded_at'], name='contributio_user_id_ee425f_idx'),
        ),
        migrations.AddConstraint(
            model_name='contributioncoveragecheckpoint',
            constraint=models.UniqueConstraint(
                condition=models.Q(supersedes__isnull=False),
                fields=('supersedes',),
                name='uniq_active_checkpoint_supersedes_target',
            ),
        ),
    ]
