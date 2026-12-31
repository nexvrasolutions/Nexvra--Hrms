from django.contrib import admin

from .models import Task, TaskCategory, TaskResponse, TaskTimeEntry

for model in (Task, TaskCategory, TaskResponse, TaskTimeEntry):
    admin.site.register(model)
