"""组合场景唯一真源、示例 JSON/CSV 闭环导入与演示数据标注测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bess_arbitrage.exceptions import ConfigValidationError
from bess_arbitrage.load_profile import (
    LOAD_PRESETS,
    annual_load_from_csv_bytes,
    build_demo_annual_hourly,
    typical_load_from_csv_bytes,
)
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.scenarios import COMBO_SCENARIOS, build_combo_config
from bess_arbitrage.simulation import simulate_project

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def test_build_demo_annual_hourly_shapes_determinism_and_note() -> None:
    """全年演示负荷生成器对 15/30/60 分钟步长与闰年均返回正确长度，结果确定且注明演示数据。"""
    for interval, expected in ((60, 8760), (30, 17520), (15, 35040)):
        arr1, note1 = build_demo_annual_hourly("daytime_factory", 2025, interval)
        arr2, note2 = build_demo_annual_hourly("daytime_factory", 2025, interval)
        assert len(arr1) == expected
        assert arr1 == arr2
        assert note1 == note2 and "演示数据" in note1
        assert min(arr1) > 0.0
    arr_leap, _ = build_demo_annual_hourly("commercial_evening", 2024, 60)
    assert len(arr_leap) == 8784
    with pytest.raises(ConfigValidationError):
        build_demo_annual_hourly("daytime_factory", 2025, 7)  # 非 60 的正整数因子应报错


@pytest.mark.parametrize("spec", COMBO_SCENARIOS, ids=[s.key for s in COMBO_SCENARIOS])
def test_combo_example_json_matches_builder_and_expected_summary(spec) -> None:
    """examples 中的组合场景 JSON 与唯一真源构建器完全一致，且仿真结果与 expected_summary 对齐。"""
    path = EXAMPLES / spec.filename
    assert path.exists(), f"缺少示例文件 {path}"
    cfg_from_file = SimulationConfig.from_json(path.read_text(encoding="utf-8"))
    cfg_built = build_combo_config(spec.key)
    assert cfg_from_file.to_dict() == cfg_built.to_dict()
    assert "演示" in cfg_from_file.tariff_source_note
    if cfg_from_file.load.enabled:
        assert "演示" in cfg_from_file.load.source_note

    res = simulate_project(cfg_from_file, keep_hourly=False)
    expected = json.loads((EXAMPLES / "expected_summary.json").read_text(encoding="utf-8"))[spec.filename]
    for field, val in expected.items():
        if val is None:
            assert res.metrics[field] is None
        else:
            assert res.metrics[field] == pytest.approx(val, rel=1e-6)


def test_example_csv_templates_import_cleanly_and_run_simulation() -> None:
    """仓库内典型日与全年 CSV 模板可直接被导入解析函数读取，并能驱动全年仿真。"""
    preset = LOAD_PRESETS["daytime_factory"]
    typ_bytes = (EXAMPLES / "load_typical_24h_template.csv").read_bytes()
    wd, we = typical_load_from_csv_bytes(typ_bytes)
    assert tuple(wd) == tuple(float(x) for x in preset.workday_24h_kw)
    assert tuple(we) == tuple(float(x) for x in preset.weekend_24h_kw)

    ann_bytes = (EXAMPLES / "load_annual_2025_demo.csv").read_bytes()
    ann = annual_load_from_csv_bytes(ann_bytes, expected_hours=8760)
    assert len(ann) == 8760 and min(ann) > 0

    cfg = SimulationConfig.from_json(
        (EXAMPLES / "demo_daytime_anti_export_demand.json").read_text(encoding="utf-8")
    ).clone_with(
        financial={"project_years": 1},
        load={"source_type": "annual_hourly", "annual_hourly_kw": list(ann)},
    )
    res = simulate_project(cfg, keep_hourly=True)
    assert res.metrics["first_year_gross_arbitrage_yuan"] > 0.0
