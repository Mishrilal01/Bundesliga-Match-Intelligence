"""Optional Prefect orchestration for the same transactional pipeline stages."""
from prefect import flow, task
from prefect.cache_policies import NO_CACHE
from sqlalchemy.exc import OperationalError

from .pipeline import run


def retry_transient(task_object, task_run, state):
    try:
        state.result()
    except OperationalError:
        return True
    except Exception:
        return False
    return False


@task(retries=3, retry_delay_seconds=[2, 4, 8], cache_policy=NO_CACHE,
      persist_result=False, retry_condition_fn=retry_transient)
def run_stage(operation):
    return operation()


def prefect_runner(step, operation):
    return run_stage.with_options(name=step, task_run_name=step)(operation)


@flow(name="Bundesliga Match Intelligence", persist_result=False)
def pipeline_flow(mode, offline, raw):
    run(mode, offline, raw, prefect_runner)

