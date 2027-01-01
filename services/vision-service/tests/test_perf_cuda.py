import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))
_perf_cuda = importlib.import_module("perf_cuda")
environment = _perf_cuda.environment
idle = _perf_cuda.idle


def s(util, apps=()):
    return {
        "util_pct": util,
        "memory_mib": 0,
        "temp_c": 40,
        "sm_mhz": 300,
        "compute_apps": list(apps),
    }


def test_idle_gpu_is_accepted():
    assert idle([s(0), s(3)], 5.0) is None


def test_busy_gpu_is_refused_by_utilisation_and_by_process():
    assert "utilisation" in idle([s(0), s(86)], 5.0)
    assert "compute processes" in idle([s(0, ["123, 2886 MiB"])], 5.0)


def test_environment_prepends_gpu_runtime(tmp_path):
    lib = tmp_path / "nvidia" / "cudnn" / "lib"
    lib.mkdir(parents=True)
    env = environment(tmp_path / "ort", tmp_path / "nvidia" / "*" / "lib")
    assert str(lib) in env["LD_LIBRARY_PATH"]
    assert str(tmp_path / "ort") in env["PYTHONPATH"]
