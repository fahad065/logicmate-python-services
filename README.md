# LogicMate — Python job service

Runs the heavy work for LogicMate's agents and automations (AI media,
document reading, long AI tasks), called by the NestJS backend. Customers'
own AI keys arrive with each job; this service holds none.

Read [`CLAUDE.md`](CLAUDE.md) for the architecture, the run flow and how to
add a job.

```bash
pip install -r requirements-dev.txt
cp .env.example .env      # set PIPELINE_SECRET and BACKEND_API_URL
uvicorn main:app --port 8001 --reload
pytest
```
