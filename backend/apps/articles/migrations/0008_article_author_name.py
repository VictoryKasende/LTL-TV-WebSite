from django.db import migrations, models


AUTHOR_NAME_FIELD = dict(
    blank=True,
    help_text="Pour un auteur qui n'a pas de compte sur le site (ex. « Apôtre Reagan Kita »). "
              "S'il est rempli, c'est ce nom qui s'affiche sur l'article, "
              "à la place du compte choisi ci-dessus.",
    max_length=150,
    verbose_name="Nom de l'auteur",
)


class Migration(migrations.Migration):

    dependencies = [
        ('articles', '0007_article_like_count'),
    ]

    operations = [
        migrations.AddField(
            model_name='article',
            name='author_name',
            field=models.CharField(**AUTHOR_NAME_FIELD),
        ),
        migrations.AddField(
            model_name='historicalarticle',
            name='author_name',
            field=models.CharField(**AUTHOR_NAME_FIELD),
        ),
    ]
