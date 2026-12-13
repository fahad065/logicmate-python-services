"""Import every job module here so it registers itself (see app/registry.py).

Adding a job: create jobs/<job_type>.py with a run(ctx) function and a
register(JobSpec(...)) call, then import it below."""
from jobs import selftest  # noqa: F401
from jobs import document_read  # noqa: F401
from jobs import invoice_read  # noqa: F401
