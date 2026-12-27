"""MFR-Econ v2：精确包络限充优先与最小必要净预放电的交割保全调节器。

研发动机（来自 v1 在病理算例上的真实复盘，不回避缺陷）
----------------------------------------------------------
上一轮 `mfr_governor.py`（下称 v1）在 N=192 盲测中证明了“低保费左尾保险”价值，但单病理根因复算也暴露两个结构问题：
1. v1 的超额判断基于**动作前**内部能量 `e_now > U_safe`，并按均匀摊销斜率 `de_release_min = ramp * e_excess / n_rem`
   要求本步净放电，一旦需要干预便执行 ``return 0.0, d_out``——直接把当前充电请求清零并反转为放电。
   后果：即便本步只需“少充一点”就能不越包络，也会被强制反转成放电，既损耗往返效率，又人为砍掉了本来能完成的
   日前充电计划，导致欠交割电量 `sum(max(0, c_da - c_real))` 在病理算例中不降反升（4,132.84 → 4,383.95 kWh）。
2. v1 判断“释放速率够不够线性斜率”而非“本步执行完是否真的越界”。当原 LP 请求本就在放电、只是放电速率
   低于平均摊销斜率时，v1 也会额外加码放电，产生不必要的干预。

MFR-Econ v2 设计（严格因果，只读当前状态与已公布日前计划）
--------------------------------------------------------------
1. **按本步动作后越界量判定**：计算本步原请求内部净增量 ``de_req = η_c·c_req - d_req/η_d``，
   只有动作后预测能量 ``e_now + de_req`` 超出安全包络上界 ``U_safe = E_max - M_up`` 且超出量大于死区
   ``min_excess_kwh`` 时才干预；原请求本身不越界则原样放行（0 干预）。
2. **精确限充优先，不盲目反转放电**：本步最大允许内部净增量为 ``de_cap = U_safe - e_now``。
   先从充电侧削减超出包络的电量 ``Δde = de_req - de_cap``（削减量不超过原内部充电量 ``η_c·c_req``）；
   若削减充电后已回到包络内，则按削减后的**净内部变化**重构成互斥充放动作输出（保留原本就有的放电需求净效果，
   绝不额外叠加无谓放电）。
3. **最小必要净预放电**：仅当把本步充电全部削减到 0 后仍超包络时，才执行净预放电，且放电内部净释放量
   **严格取回到包络上界所需的精确差值**（不多放一度无效电），并受单步功率、SOC 下限与剩余日放电配额保护。
4. **日前净充电时段保护**：对必须净预放电的场景，若当前时段本身日前计划为大额净充电（``b_da[t] > 0``）且
   距离前瞻峰值仍有多个可调整步（``imax >= 1``），则将非紧迫的预放电量按剩余非当前充电窗口均匀递延，
   只在紧迫硬缺口（超过 ``urgent_deficit_ratio`` 比例）部分本步执行，减少对日前充电承诺的直接挤占。

非预见性说明：全部输入仅含当前 SOC、已发生日放电、已公布日前充放电计划 ``b_da`` 与给定 ``c_da_now``，
不读取任何当前或未来实时电价；篡改未来实时价格对当前及历史动作影响严格为 0.0。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from bess_arbitrage.causal_market import BatteryPhysics


@dataclass(frozen=True)
class MFREconConfig:
    """MFR-Econ v2 精确包络调节器配置参数。

    Attributes:
        enabled: 是否启用 v2 调节层（False 时动作原样返回，等价消融）。
        lookahead_hours: 日前净充电计划前瞻窗口小时数。
        min_excess_kwh: 动作后超包络能量触发干预的最小死区（kWh）。
        allow_pre_discharge: 当纯限充不足以回到包络时，是否允许最小必要净预放电。
        defer_da_charge_period_ratio: 在日前净充电时段触发预放电时，非紧迫部分按剩余调整步递延的比例（0~1，0 表示完全递延非紧迫部分）。
    """

    enabled: bool = True
    lookahead_hours: float = 12.0
    min_excess_kwh: float = 2.0
    allow_pre_discharge: bool = True
    defer_da_charge_period_ratio: float = 0.5

    def __post_init__(self) -> None:
        if self.lookahead_hours <= 0.0:
            raise ValueError("lookahead_hours 必须为正数")
        if self.min_excess_kwh < 0.0:
            raise ValueError("min_excess_kwh 不能为负")
        if not (0.0 <= self.defer_da_charge_period_ratio <= 1.0):
            raise ValueError("defer_da_charge_period_ratio 必须位于 [0, 1] 内")


def compute_mfr_econ_action(
    c_req: float,
    d_req: float,
    *,
    e_now: float,
    used_dis_day_kwh: float,
    rem_da_dis_kwh: float,
    t: int,
    b_da: np.ndarray,
    phys: BatteryPhysics,
    dt_hours: float = 1.0,
    econ_cfg: MFREconConfig | None = None,
) -> dict[str, Any]:
    """纯函数计算 MFR-Econ v2 最小修正动作（输出严格互斥的交流侧充/放电量 kWh）。

    参数
    ----
    c_req, d_req : LP 与原生走廊/配额层给出的本步交流充/放电请求电量（kWh）。
    e_now : 当前动作前电池内部储电量（kWh）。
    used_dis_day_kwh, rem_da_dis_kwh : 当日已放电量与剩余日前放电承诺（用于日预算保护，单位 kWh）。
    t : 当前全局时段索引；b_da : 全时段日前计划内部能量净增量序列（``η_c·c_da - d_da/η_d``）。
    phys : 电池物理参数；dt_hours : 时段长度；econ_cfg : v2 参数配置。

    返回字典字段
    ------------
    ``c_kwh, d_kwh``（修正后互斥交流充/放电量）、``intervened``（是否改变原请求）、
    ``action_type``（``none / limit_charge / pre_discharge``）、``u_safe_kwh``、
    ``excess_after_req_kwh``（原请求执行后的预测超包络量）、``charge_cut_kwh`` 与 ``pre_dis_added_kwh``。
    """
    ec = econ_cfg or MFREconConfig()
    # 入口先做净功率互斥分解：保证任何返回分支输出的 c_kwh/d_kwh 均严格互斥（对下游净功率投影完全等价）
    net_req_ac = max(0.0, float(c_req)) - max(0.0, float(d_req))
    c_in = max(0.0, net_req_ac)
    d_in = max(0.0, -net_req_ac)
    base_out = {
        "c_kwh": c_in,
        "d_kwh": d_in,
        "intervened": False,
        "action_type": "none",
        "u_safe_kwh": float(phys.e_max),
        "excess_after_req_kwh": 0.0,
        "charge_cut_kwh": 0.0,
        "pre_dis_added_kwh": 0.0,
    }
    if not ec.enabled or dt_hours <= 0.0:
        return base_out

    arr = np.asarray(b_da, dtype=float).ravel()
    n_total = arr.size
    ti = int(t)
    if ti < 0 or ti >= n_total:
        raise ValueError(f"t={t} 超出 b_da 有效索引范围 [0, {n_total})")
    n_look = max(1, int(round(ec.lookahead_hours / float(dt_hours))))
    k_end = min(n_total, ti + 1 + n_look)
    b_seg = arr[ti + 1 : k_end]
    if b_seg.size == 0:
        return base_out

    cb = np.cumsum(b_seg)
    imax = int(np.argmax(cb))
    m_up = float(max(0.0, cb[imax]))
    u_safe = float(phys.e_max) - m_up

    eta_c = float(phys.eta_c)
    eta_d = float(phys.eta_d)
    # 原请求的内部能量净增量（正为充、负为放）
    de_req = eta_c * c_in - d_in / eta_d
    excess_after = (float(e_now) + de_req) - u_safe
    base_out["u_safe_kwh"] = u_safe
    base_out["excess_after_req_kwh"] = max(0.0, float(excess_after))
    if excess_after <= ec.min_excess_kwh:
        return base_out

    # 需要回到包络：目标本步结束内部净变化上限 de_cap（消除超出量中大于死区的部分，保留 min_excess/2 微裕度防贴边抖动）
    # 目标：动作后剩余超出量收敛到死区的一半（减少贴边抖动，又不大过度放电）
    de_target = (u_safe - float(e_now)) + 0.5 * float(ec.min_excess_kwh)
    delta_de = de_req - de_target
    if delta_de <= 1e-9:
        return base_out

    # 第一步：优先削减内部充电（绝不超额削减到把内部净充电变负，除非本来就需要净放电）
    c_int_req = eta_c * c_in
    cut_c_int = min(c_int_req, delta_de)
    de_after_limit = de_req - cut_c_int

    if de_after_limit <= de_target + 1e-6:
        # 纯限充即满足包络：按净内部变化 de_after_limit 输出互斥动作（保留原放电的净贡献）
        c_out = max(0.0, de_after_limit) / eta_c if de_after_limit >= 0.0 else 0.0
        d_out = max(0.0, -de_after_limit) * eta_d if de_after_limit < 0.0 else 0.0
        # 物理 SOC/功率/配额保护
        c_cap_soc = max(0.0, float(phys.e_max) - float(e_now)) / eta_c
        c_out = min(c_out, float(phys.p_slot_e), c_cap_soc)
        d_cap_soc = max(0.0, float(e_now) - float(phys.e_min)) * eta_d
        d_cap_budget = max(0.0, float(phys.daily_dis_budget) - float(used_dis_day_kwh) - max(0.0, float(rem_da_dis_kwh)))
        d_out = min(d_out, float(phys.p_slot_e), d_cap_soc, d_cap_budget)
        chg = abs(c_out - c_in) > 1e-7 or abs(d_out - d_in) > 1e-7
        return {
            "c_kwh": float(c_out),
            "d_kwh": float(d_out),
            "intervened": bool(chg),
            "action_type": "limit_charge" if chg else "none",
            "u_safe_kwh": u_safe,
            "excess_after_req_kwh": max(0.0, float(excess_after)),
            "charge_cut_kwh": float(max(0.0, c_in - c_out)),
            "pre_dis_added_kwh": 0.0,
        }

    # 第二步：纯限充到 c=0 仍不够，需要最小必要净预放电
    if not ec.allow_pre_discharge:
        c_out = 0.0
        d_out = min(d_in, float(phys.p_slot_e), max(0.0, float(e_now) - float(phys.e_min)) * eta_d)
        return {
            "c_kwh": 0.0,
            "d_kwh": float(max(0.0, d_out)),
            "intervened": abs(d_out - d_in) > 1e-7 or c_in > 1e-7,
            "action_type": "limit_charge",
            "u_safe_kwh": u_safe,
            "excess_after_req_kwh": max(0.0, float(excess_after)),
            "charge_cut_kwh": float(c_in),
            "pre_dis_added_kwh": 0.0,
        }

    # 所需的总内部净释放量（相对当前 e_now 降到目标能量）
    target_rel_int = max(0.0, float(e_now) - (u_safe + 0.5 * float(ec.min_excess_kwh)))
    # 在日前净充电时段（b_da[t] > 0）且后面还有调整步时，非紧迫缺口适度递延
    n_rem = max(1, imax + 1)
    b_now = float(arr[ti])
    if b_now > 1e-6 and imax >= 1 and ec.defer_da_charge_period_ratio > 0.0:
        urgent_floor = target_rel_int * (1.0 - ec.defer_da_charge_period_ratio)
        step_rel_int = max(urgent_floor, target_rel_int / float(n_rem))
        # 递延仅在依然处于非物理极限且当前原请求净放电已覆盖一部分时不加码；这里取本步最小必要份额
        rel_int_now = min(target_rel_int, step_rel_int)
        # 若原请求本身净释放已足够覆盖该最小必要份额，无需额外干预（前面分支已拦截超限，故此处主要处理 c=0 情形）
        d_target_ac = rel_int_now * eta_d
    else:
        d_target_ac = target_rel_int * eta_d

    # 必须包含原请求的净放电效果，取净内部缺口对应的精确交流放电目标
    de_after_zero_c = -d_in / eta_d
    if de_after_zero_c <= de_target + 1e-6 and d_in > d_target_ac:
        # 原请求纯放电本身已满足包络（且只是因递延份额小于原请求），优先保留原经济放电不削减
        d_target_ac = max(d_target_ac, d_in)

    d_cap_soc = max(0.0, float(e_now) - float(phys.e_min)) * eta_d
    d_cap_budget = max(0.0, float(phys.daily_dis_budget) - float(used_dis_day_kwh) - max(0.0, float(rem_da_dis_kwh)))
    d_out = min(float(phys.p_slot_e), float(d_target_ac), d_cap_soc, d_cap_budget)
    c_out = 0.0
    chg = abs(c_out - c_in) > 1e-7 or abs(d_out - d_in) > 1e-7
    return {
        "c_kwh": float(c_out),
        "d_kwh": float(max(0.0, d_out)),
        "intervened": bool(chg),
        "action_type": "pre_discharge" if chg else "none",
        "u_safe_kwh": u_safe,
        "excess_after_req_kwh": max(0.0, float(excess_after)),
        "charge_cut_kwh": float(max(0.0, c_in - c_out)),
        "pre_dis_added_kwh": float(max(0.0, d_out - d_in) + (c_in - c_out if d_in < 1e-9 else 0.0)),
    }
