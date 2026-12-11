"""
Celery app for the beat scheduler, run with celery -A app.tasks.beat beat.

Beat only sends each scheduled task by name, and Celery sends a task it has not loaded by name
as well. Clearing the include list keeps beat from loading every task module and the services
behind them, which the workers need and beat never runs.
"""

from app.tasks.celery_app import celery_app

celery_app.conf.include = []
