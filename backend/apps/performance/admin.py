from django.contrib import admin

from .models import BadgeAward, BadgeCategory, MonthlyReport

for model in (BadgeAward, BadgeCategory, MonthlyReport):
    admin.site.register(model)
