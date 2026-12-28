"""The background job engine: the schedules, the dispatcher, the worker process, outside
actions exactly once, quiet hours, and the database client bound to one job's business.

    services/background/schedules.py   every schedule (the old main.py loops), per business
    services/background/dispatcher.py  queues the due schedules on each business's own clock
    services/background/worker.py      claims fairly, runs, retries, recovers (backend/worker.py runs it)
    services/background/actions.py     outside actions, recorded before they start, never repeated
    services/background/outbox.py      messages held during quiet hours, sent when they end
    services/background/clock.py       a business's time zone and quiet hours
    services/background/job_client.py  the database client a job gets: its own business only
"""
