"""Compile the sibling and retry experiments without contacting a cluster."""
from kfp import compiler, dsl


@dsl.container_component
def healthy_control():
    return dsl.ContainerSpec(image="python:3.12-slim", command=["python", "-c"],
                             args=["print('control completed')"])


@dsl.container_component
def missing_image():
    return dsl.ContainerSpec(image="registry.invalid/safeheal/missing:v1",
                             command=["echo"], args=["unexpected image resolution"])


@dsl.pipeline(name="safeheal-task-attribution")
def attribution_pipeline():
    healthy_control().set_caching_options(False)
    missing_image().set_caching_options(False)


@dsl.container_component
def fail_predictably():
    return dsl.ContainerSpec(image="python:3.12-slim", command=["python", "-c"],
                             args=["raise SystemExit(17)"])


@dsl.pipeline(name="safeheal-retry-isolation")
def retry_pipeline():
    fail_predictably().set_caching_options(False).set_retry(num_retries=1, policy="OnFailure")


@dsl.pipeline(name="safeheal-inherited-policy")
def inherited_pipeline():
    fail_predictably().set_caching_options(False).set_retry(num_retries=1)


@dsl.container_component
def fail_first_attempt():
    # The pinned Argo compiler sets this variable on retry-enabled executors.
    # A missing index must never look like a successful recovery.
    return dsl.ContainerSpec(
        image="python:3.12-slim", command=["python", "-c"],
        args=["import os; raise SystemExit(0 if os.environ.get('KFP_RETRY_INDEX') == '1' else 17)"],
    )


@dsl.pipeline(name="safeheal-retry-recovery")
def recovery_pipeline():
    fail_first_attempt().set_caching_options(False).set_retry(num_retries=1, policy="OnFailure")



if __name__ == "__main__":
    for name, fn in (("attribution", attribution_pipeline), ("inherited", inherited_pipeline),
                     ("retry", retry_pipeline), ("recovery", recovery_pipeline)):
        compiler.Compiler().compile(pipeline_func=fn, package_path=f"safeheal-{name}.yaml")
