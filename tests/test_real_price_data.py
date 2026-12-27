"""真实公开电价适配器与离线快照完整性、单位换算、截断保护测试。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from bess_arbitrage.real_price_data import (
    apply_da_level_shock,
    build_ote_price_data,
    build_sd_profile_price_data,
    load_ote_hourly_snapshot,
    load_sd_official_profile,
    parse_eleciq_spot_payload,
    parse_ote_hourly_csv,
)

ROOT = Path(__file__).resolve().parents[1]


def test_sd_official_profile_values_and_label_discrepancy() -> None:
    p = load_sd_official_profile()
    assert p["is_real_public"] is True and p["is_daily_series"] is False
    assert p["labels"][0] == "1:00" and p["labels"][-1] == "24:00"
    assert float(np.max(p["da_yuan_kwh"])) == pytest.approx(0.432661)
    assert float(np.min(p["da_yuan_kwh"])) == pytest.approx(-0.005371)
    # 原图 -5.371 印于第 13 行（标签 13:00，下标 12），差异说明必须保留披露
    assert int(np.argmin(p["da_yuan_kwh"])) == 12
    assert "13:00" in p["label_discrepancy_note"] and "12:00" in p["label_discrepancy_note"]
    assert int(np.argmax(p["da_yuan_kwh"])) == 18
    assert float(np.min(p["rt_yuan_kwh"])) == pytest.approx(0.072357)
    assert float(np.max(p["rt_yuan_kwh"])) == pytest.approx(0.472549)
    assert float(np.min(p["lt_yuan_kwh"])) == pytest.approx(0.154781)
    assert float(np.max(p["lt_yuan_kwh"])) == pytest.approx(0.403992)
    assert p["market_fee_standards_yuan_per_mwh"]["系统运行费用"] == pytest.approx(88.7)


def test_ote_snapshot_sha256_and_fx_conversion(tmp_path: Path) -> None:
    s = load_ote_hourly_snapshot()
    assert s.is_real_public and len(s.values_native) == 28 * 24
    assert min(s.values_native) == pytest.approx(-45.87)
    assert max(s.values_native) == pytest.approx(624.06)
    arr = s.values_yuan_per_kwh(7.8)
    assert arr[0] == pytest.approx(s.values_native[0] * 7.8 / 1000.0)

    # 篡改临时副本一个字节必须触发 SHA-256 拒绝
    cp = tmp_path / "bad.csv"
    raw = (ROOT / "examples" / "data" / "ote_dayahead_hourly_20260601_20260628.csv").read_text(encoding="utf-8")
    cp.write_text(raw.replace("price_eur_mwh", "price_eur_mwh", 1) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        load_ote_hourly_snapshot(csv_path=cp)


def test_parse_ote_rejects_gap_or_short_series() -> None:
    txt = "date,time_from,time_to,price_eur_mwh\n" + "\n".join(
        f"2026-06-01,{h:02d}:00,{h+1:02d}:00,100.0" for h in range(23)
    )
    with pytest.raises(ValueError, match="行数不符"):
        parse_ote_hourly_csv(txt, "2026-06-01", 1)


def test_eleciq_truncated_payload_rejected_by_default() -> None:
    times = ["00:15", "00:30", "00:45", "01:00", "01:15", "01:30", "01:45", "02:00", "02:15", "02:30", "02:45", "03:00"]
    pts = [{"tradeDate": "2026-12-18", "time": tm, "dayAhead": 330.0, "realTime": 350.0} for tm in times]
    payload = {
        "meta": {"access": {"truncated": True, "visibleRows": 12, "totalRows": 96}, "source": "山东日前实时价格"},
        "data": {"points": pts},
    }
    with pytest.raises(ValueError, match="截断"):
        parse_eleciq_spot_payload(payload)
    s = parse_eleciq_spot_payload(payload, allow_truncated=True)
    assert len(s.values_native) == 12 and s.meta["truncated"] is True


def test_profile_price_data_zero_shock_is_pure_official_prices() -> None:
    p = load_sd_official_profile()
    data, info = build_sd_profile_price_data(p, days=7, rt_shock_std_yuan_per_kwh=0.0)
    assert info["is_synthetic_rt"] is False
    assert np.allclose(data.p_da[:24], p["da_yuan_kwh"])
    assert np.allclose(data.p_rt[:24], p["rt_yuan_kwh"])
    assert np.allclose(data.p_da_hat, data.p_da)
    data_s, info_s = build_sd_profile_price_data(p, days=7, rt_shock_std_yuan_per_kwh=0.05)
    assert info_s["is_synthetic_rt"] is True
    assert np.allclose(data_s.p_da, data.p_da) and not np.allclose(data_s.p_rt, data.p_rt)


def test_ote_price_data_preserves_real_da_and_rt_baseline() -> None:
    s = load_ote_hourly_snapshot()
    d0, info0 = build_ote_price_data(s, fx_cny_per_eur=7.8, rt_rel_spread_std=0.0)
    assert info0["is_synthetic_rt"] is False and d0.days == 28
    assert np.allclose(d0.p_rt, d0.p_da)
    assert d0.p_da.min() < 0.0  # 保留真实负电价
    assert info0["native_price_max_eur_mwh"] == pytest.approx(624.06)


def test_da_level_shock_preserves_forecast_and_uniform_day_shift() -> None:
    p = load_sd_official_profile()
    base, _ = build_sd_profile_price_data(p, days=4, rt_shock_std_yuan_per_kwh=0.0)
    shocked, info = apply_da_level_shock(base, 0.10, seed=777)
    assert np.allclose(shocked.p_da_hat, base.p_da_hat)  # 预测不含未来冲击
    assert info["forecast_p_da_hat_uncontaminated"] is True
    diff = shocked.p_da - base.p_da
    for d in range(4):
        seg = diff[d * 24 : (d + 1) * 24]
        assert np.allclose(seg, seg[0])  # 同一天整体平移同一 delta_d
