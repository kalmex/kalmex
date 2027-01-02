"""The background job engine: the schedules, the dispatcher, the worker process, and the
database client bound to one job's business.

    services/background/schedules.py   every schedule, per business
    services/background/dispatcher.py  queues the due schedules on each business's own clock
    services/background/worker.py      claims fairly, runs, retries, recovers (backend/worker.py runs it)
    services/background/clock.py       a business's local time
    services/background/job_client.py  the database client a job gets: its own business only
"""
