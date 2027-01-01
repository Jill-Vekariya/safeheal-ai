"""Optional KFP v2 example. Compilation only. Never submits a run."""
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


if __name__ == "__main__":
    compiler.Compiler().compile(pipeline_func=attribution_pipeline,
                                package_path="safeheal-attribution.yaml")
