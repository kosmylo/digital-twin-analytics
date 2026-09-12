class BackendDatabaseRouter:
    """
    Routes all operations on specific Django apps to 'backend_db'.
    """

    DJANGO_APPS = [
        'auth', 'contenttypes', 'sessions', 'admin',  # Default Django apps
        'token_blacklist', 'authtoken', # Default rest-framework apps
        'authentication',  
        'card_feed',
        'agent_gateway',
        'django_cache',   # the shared cache table (approval tokens, fixtures)
    ]

    # Generated-result tables: written by the card_feed jobs into backend_db and
    # read through the unmanaged data_analytics models. Both are routed to
    # backend_db, so readers see exactly what the writers wrote.
    GENERATED_TABLES = {"day_ahead_total_load_forecast", "n1_day_ahead_classification"}

    def db_for_read(self, model, **hints):
        """
        Direct read operations for specific apps, and for the generated-result
        tables whichever app reads them, to 'backend_db'.
        """
        if model._meta.app_label in self.DJANGO_APPS or model._meta.db_table in self.GENERATED_TABLES:
            return 'backend_db'
        return 'default'

    def db_for_write(self, model, **hints):
        """
        Direct write operations for specific apps to 'backend_db'.
        """
        if model._meta.app_label in self.DJANGO_APPS or model._meta.db_table in self.GENERATED_TABLES:
            return 'backend_db'
        return 'default'

    def allow_relation(self, obj1, obj2, **hints):
        """
        Allow relations if both models are in the same database.
        """
        db_set = {'default', 'backend_db'}
        if obj1._state.db in db_set and obj2._state.db in db_set:
            return True
        return None

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        """
        Ensure only specific apps are migrated to 'backend_db'.
        """
        if app_label in self.DJANGO_APPS:
            return db == 'backend_db'
        return db == 'default'