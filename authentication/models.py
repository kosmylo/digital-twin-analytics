from django.db import models
from django.contrib.auth.models import AbstractUser

USER_ROLE_CHOICES = (
    ('Operator', 'Operator'),
    ('Developer', 'Developer'),
)

class User(AbstractUser):
    role = models.CharField(max_length=40, choices=USER_ROLE_CHOICES)