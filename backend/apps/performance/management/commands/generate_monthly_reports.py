"""Create missing monthly performance reports. The scheduled `reconcile_attendance` job already
does this; run it by hand to see the count. Existing reports are never changed."""

from django.core.management.base import BaseCommand

from apps.performance.services import generate_due


class Command(BaseCommand):
    help = "Create the missing monthly performance reports of finished months."

    def handle(self, *args, **options):
        self.stdout.write(f"{generate_due()} report(s) created.")
