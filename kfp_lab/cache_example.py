"""Compile two variants and verify isolation with the real local KFP cache."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kfp import compiler, dsl, local
from kfp.local.docker_task_handler import DockerTaskHandler
from kfp.local.status import Status

from kfp_lab.cache_guard import compare


def build_pipeline(dtype):
    @dsl.container_component
    def emit(flag: dsl.OutputPath(dtype)):
        return dsl.ContainerSpec(
            image="busybox:1.36",
            command=["sh", "-c", 'mkdir -p "$(dirname "$1")" && printf false > "$1"'],
            args=["emit", flag],
        )

    @dsl.pipeline(name="safeheal-cache-contract")
    def pipeline() -> dtype:
        return emit().outputs["flag"]

    return pipeline


def write_output(handler):
    path = Path(handler.full_command[-1])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("false", encoding="utf-8")
    return Status.SUCCESS


def demonstrate(directory):
    directory.mkdir(parents=True, exist_ok=False)
    previous, current = build_pipeline(str), build_pipeline(bool)
    before, after = directory / "before.yaml", directory / "after.yaml"
    for pipeline, path in ((previous, before), (current, after)):
        compiler.Compiler().compile(pipeline_func=pipeline, package_path=str(path))
    report = compare(before, after)
    if report["changes"] != [{"component": "comp-emit", "output": "flag",
                              "before": "STRING", "after": "BOOLEAN", "cache": "automatic"}]:
        raise AssertionError("Expected exactly one changed Boolean declaration")
    with TemporaryDirectory() as root, patch.object(
        DockerTaskHandler, "run", autospec=True, side_effect=write_output
    ) as run:
        def use_cache(version):
            local.init(runner=local.DockerRunner(), pipeline_root=root,
                       cache_root=str(Path(root) / version), enable_caching=True)

        use_cache("v1")
        first = previous().output
        shared = current().output
        shared_calls = run.call_count
        use_cache("v2")
        isolated = current().output
        repeated = current().output
        if first != "false" or isolated is not False or repeated is not False:
            raise AssertionError("The isolated cache did not preserve the declared types")
        if run.call_count != shared_calls + 1:
            raise AssertionError("Expected one fresh execution and one repeat cache hit")
        if not ((shared == "false" and shared_calls == 1) or
                (shared is False and shared_calls == 2)):
            raise AssertionError("Unexpected shared-cache result")
    print(f"Shared cache: {shared!r} ({type(shared).__name__}). "
          f"Fresh cache: {isolated!r} ({type(isolated).__name__}). Repeat hit verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New directory for both compiled files")
    demonstrate(parser.parse_args().directory)
