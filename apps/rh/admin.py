from django.contrib import admin

from .models import Conge, Employe, Planning, Presence, Prime

for m in (Employe, Planning, Presence, Conge, Prime):
    admin.site.register(m)
