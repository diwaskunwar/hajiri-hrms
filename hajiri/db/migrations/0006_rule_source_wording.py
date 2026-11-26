"""
Rewords the source of the payroll rule for the per-day divisor, which an earlier version showed HR as a broken link.
A new install has the current wording from the start, so there is nothing to change.
"""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('hajiri', '0005_model_state_fixes')]

    operations = []
