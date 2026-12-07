from django.apps import AppConfig


class CatalogConfig(AppConfig):  # type: ignore[misc]
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.catalog"
