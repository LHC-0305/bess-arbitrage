"""五省可选峰谷分时模板（纯增量模块，不接入默认模型、不参与主数字与头条计算）。

统一规则：
1. 模板均默认不启用，不覆盖江苏 426 号文默认场景；跨省不做最大峰谷价差排名，单月样本价差不年化。
2. 终端分时电价 = 非浮动分项合计 + 倍率 × 浮动基数合计；capacity_charge（容需量基本电费）永不参与浮动。
3. 深圳不在广东模板覆盖范围内，直接请求抛 ValueError；直接参与市场用户（direct_market）不静默套用分时模板。
4. 辽宁 ln_441 为 experimental：制度基数（441 号文代理+线损+输配）与 2026-12 快照（仅代理价）冲突未裁决。
"""

from __future__ import annotations

ALLOWED_USER_IDENTITIES = ("agency", "agency_1p5", "direct_market")
SUPPORTED_PRICE_USER_IDENTITIES = ("agency", "agency_1p5")
USER_IDENTITY_LABELS = {
    "agency": "电网企业代理购电工商业用户（1 倍代理购电价格）",
    "agency_1p5": "1.5 倍代理购电价格执行用户（按政策列明范围执行，价格计算仅放大代理购电分项）",
    "direct_market": "直接参与电力市场交易用户（不静默套用行政分时模板）",
}

SH_FLOATING_COMPONENTS = {
    "agency_price": True,
    "line_loss": False,
    "transmission_energy": True,
    "system_op": False,
    "capacity_compensation": False,
    "fund": False,
}
ZJ_FLOATING_COMPONENTS = {
    "agency_price": True,
    "line_loss": True,
    "transmission_energy": False,
    "system_op": True,
    "capacity_compensation": False,
    "fund": False,
}
GD_FLOATING_COMPONENTS = {
    "agency_price": True,
    "line_loss": True,
    "transmission_energy": True,
    "system_op": True,
    "capacity_compensation": False,
    "fund": False,
}
SD_FLOATING_COMPONENTS = {
    "agency_price": True,
    "line_loss": True,
    "transmission_energy": False,
    "system_op": True,
    "capacity_compensation": True,
    "fund": False,
}
LN_441_FLOATING_COMPONENTS = {
    "agency_price": True,
    "line_loss": True,
    "transmission_energy": True,
    "system_op": False,
    "capacity_compensation": False,
    "fund": False,
}
LN_SNAPSHOT_FLOATING_COMPONENTS = {
    "agency_price": True,
    "line_loss": False,
    "transmission_energy": False,
    "system_op": False,
    "capacity_compensation": False,
    "fund": False,
}

PROVINCE_TEMPLATES: dict[str, dict] = {
    "sh_50": {
        "province": "上海市",
        "schema_version": "1.0",
        "template_status": "verified",
        "verified": True,
        "unverified_fields": [
            "2026-12 分电压等级官方代理购电价原表",
            "发改能源规〔2025〕1656号后现货运行市场化衔接最新细则",
        ],
        "doc_no": "沪发改价管〔2022〕50号",
        "related_doc_nos": [
            "2024 年 5 月深谷通知（沪发改价管〔2024〕14号，2024-03-27 发、2024-05-01 施行）",
            "2024-06-12 深谷扩围通知（2024-09-01 起施行）",
            "2025-10-01 代理购电分时口径通知（2025-08-15 发）",
        ],
        "effective_from": "2023-01-01",
        "effective_to": "长期执行至新政替代（按监管周期月度电价表动态更新基数）",
        "regulatory_period_version": "第四监管周期（2026–2028）适用代理购电衔接说明；时段框架自 50 号文执行",
        "user_identity": "agency",
        "user_identities_supported": ["agency", "agency_1p5"],
        "user_identity_enum": list(ALLOWED_USER_IDENTITIES),
        "user_class": "两部制（大工业/一般工商业按变压器容量或电压档划分）与单一制",
        "user_class_groups": ["two_part", "single_part"],
        "voltage_level": "按电压等级分档（2026-12 原表待核，分项数值由调用方按当月官方表传入）",
        "season_months": {
            "summer_two": [7, 8],
            "sep_two": [9],
            "winter_two": [1, 12],
            "other_two": [2, 3, 4, 5, 6, 10, 11],
            "summer_winter_single": [1, 7, 8, 9, 12],
            "other_single": [2, 3, 4, 5, 6, 10, 11],
        },
        "holiday_rule": "仅大工业（two_part 中的大工业）在春节、劳动节、国庆及法定节假日与 2–6 月、9–11 月休息日的 00:00–06:00、22:00–24:00 执行深谷（倍率 0.2）；其他用户身份不执行深谷",
        "segments": [
            {"season_group": "sh_summer_two", "user_class_group": "two_part", "months": [7, 8], "period_type": "尖峰", "start": "12:00", "end": "14:00", "override": False},
            {"season_group": "sh_summer_two", "user_class_group": "two_part", "months": [7, 8], "period_type": "峰", "start": "08:00", "end": "12:00", "override": False},
            {"season_group": "sh_summer_two", "user_class_group": "two_part", "months": [7, 8], "period_type": "峰", "start": "14:00", "end": "15:00", "override": False},
            {"season_group": "sh_summer_two", "user_class_group": "two_part", "months": [7, 8], "period_type": "峰", "start": "18:00", "end": "21:00", "override": False},
            {"season_group": "sh_summer_two", "user_class_group": "two_part", "months": [7, 8], "period_type": "谷", "start": "22:00", "end": "24:00", "override": False},
            {"season_group": "sh_summer_two", "user_class_group": "two_part", "months": [7, 8], "period_type": "谷", "start": "00:00", "end": "06:00", "override": False},
            {"season_group": "sh_sep_two", "user_class_group": "two_part", "months": [9], "period_type": "峰", "start": "08:00", "end": "15:00", "override": False},
            {"season_group": "sh_sep_two", "user_class_group": "two_part", "months": [9], "period_type": "峰", "start": "18:00", "end": "21:00", "override": False},
            {"season_group": "sh_sep_two", "user_class_group": "two_part", "months": [9], "period_type": "谷", "start": "22:00", "end": "24:00", "override": False},
            {"season_group": "sh_sep_two", "user_class_group": "two_part", "months": [9], "period_type": "谷", "start": "00:00", "end": "06:00", "override": False},
            {"season_group": "sh_winter_two", "user_class_group": "two_part", "months": [1, 12], "period_type": "尖峰", "start": "19:00", "end": "21:00", "override": False},
            {"season_group": "sh_winter_two", "user_class_group": "two_part", "months": [1, 12], "period_type": "峰", "start": "08:00", "end": "11:00", "override": False},
            {"season_group": "sh_winter_two", "user_class_group": "two_part", "months": [1, 12], "period_type": "峰", "start": "18:00", "end": "19:00", "override": False},
            {"season_group": "sh_winter_two", "user_class_group": "two_part", "months": [1, 12], "period_type": "谷", "start": "22:00", "end": "24:00", "override": False},
            {"season_group": "sh_winter_two", "user_class_group": "two_part", "months": [1, 12], "period_type": "谷", "start": "00:00", "end": "06:00", "override": False},
            {"season_group": "sh_other_two", "user_class_group": "two_part", "months": [2, 3, 4, 5, 6, 10, 11], "period_type": "峰", "start": "08:00", "end": "11:00", "override": False},
            {"season_group": "sh_other_two", "user_class_group": "two_part", "months": [2, 3, 4, 5, 6, 10, 11], "period_type": "峰", "start": "18:00", "end": "21:00", "override": False},
            {"season_group": "sh_other_two", "user_class_group": "two_part", "months": [2, 3, 4, 5, 6, 10, 11], "period_type": "谷", "start": "22:00", "end": "24:00", "override": False},
            {"season_group": "sh_other_two", "user_class_group": "two_part", "months": [2, 3, 4, 5, 6, 10, 11], "period_type": "谷", "start": "00:00", "end": "06:00", "override": False},
            {"season_group": "sh_summer_winter_single", "user_class_group": "single_part", "months": [1, 7, 8, 9, 12], "period_type": "峰", "start": "06:00", "end": "22:00", "override": False},
            {"season_group": "sh_summer_winter_single", "user_class_group": "single_part", "months": [1, 7, 8, 9, 12], "period_type": "谷", "start": "22:00", "end": "24:00", "override": False},
            {"season_group": "sh_summer_winter_single", "user_class_group": "single_part", "months": [1, 7, 8, 9, 12], "period_type": "谷", "start": "00:00", "end": "06:00", "override": False},
            {"season_group": "sh_other_single", "user_class_group": "single_part", "months": [2, 3, 4, 5, 6, 10, 11], "period_type": "峰", "start": "06:00", "end": "22:00", "override": False},
            {"season_group": "sh_other_single", "user_class_group": "single_part", "months": [2, 3, 4, 5, 6, 10, 11], "period_type": "谷", "start": "22:00", "end": "24:00", "override": False},
            {"season_group": "sh_other_single", "user_class_group": "single_part", "months": [2, 3, 4, 5, 6, 10, 11], "period_type": "谷", "start": "00:00", "end": "06:00", "override": False},
        ],
        "default_unassigned_period": "平",
        "ratios": {
            "two_part": {"尖峰": 2.25, "峰": 1.80, "平": 1.00, "谷": 0.40, "深谷": 0.20},
            "sh_other_two_peak_override": {"peak_ratio": 1.60, "valley_ratio": 0.50},
            "single_part_summer_winter": {"峰": 1.20, "谷": 0.55},
            "single_part_other": {"峰": 1.17, "谷": 0.55},
        },
        "floating_components": SH_FLOATING_COMPONENTS,
        "floating_base_note": "上海 2025-10-01 起口径：代理购电价 + 电度输配电价参与浮动；线损、系统运行费、基金及容需量基本电费不浮动",
        "capacity_charge": {
            "participates_in_tou_float": False,
            "note": "容需量基本电费（最大需量元/kW·月或变压器容量元/kVA·月）单列不浮动",
        },
        "source_url": "https://www.shanghai.gov.cn/gwk/search/content/e2652e3ab7ee49438d6e82af8880b160",
        "extra_source_urls": [
            "https://www.shanghai.gov.cn/gwk/search/content/67b140dd1dc04310b5517520013d2aab",
            "https://fgw.sh.gov.cn/fgw_jggl/20240613/c753f8153e15492898c2ea3737ee93d5.html",
            "https://fgw.sh.gov.cn/ys-szgyjcssfw-1.4.2/20240819/3710f25d5de44f12abbe6c9f3302f3e0.html",
        ],
        "source_level": "层级A",
        "deep_valley_rule": {
            "eligible_class": "大工业（两部制）",
            "non_large_industrial_applies": False,
            "holiday_dates_calendar_embedded": False,
            "deep_valley_windows": [("00:00", "06:00"), ("22:00", "24:00")],
            "deep_valley_ratio": 0.2,
        },
        "snapshot_samples_2025_03": {
            "source_url": "https://www.95598.cn/omg-static//omg-static/99302251538094746908202042998433.pdf",
            "sample_month": "2025-03",
            "source_level": "层级A（国网 95598 官方历史电价表快照）",
            "agency_base_yuan_per_kwh": 0.4427,
            "transmission_energy_yuan_per_kwh": 0.1456,
            "fund_yuan_per_kwh": 0.029115,
            "other_non_float_yuan_per_kwh": 0.046085,
            "other_non_float_note": "约 0.046 元/kWh，列名未确认，只作口径校验不作报价",
            "rows": [
                {
                    "user_identity": "agency",
                    "published_flat_yuan": 0.6635,
                    "published_peak_yuan": 1.0165,
                    "published_valley_yuan": 0.3693,
                    "peak_ratio": 1.6,
                    "valley_ratio": 0.5,
                },
                {
                    "user_identity": "agency_1p5",
                    "published_flat_yuan": 0.8848,
                    "published_peak_yuan": 1.3706,
                    "published_valley_yuan": 0.4800,
                    "peak_ratio": 1.6,
                    "valley_ratio": 0.5,
                },
            ],
        },
        "entry_only_note": "可选模板，不进入默认模型与 README 主数字，不参与跨省最大峰谷价差排名",
    },
    "zj_112": {
        "province": "浙江省",
        "schema_version": "1.0",
        "template_status": "verified",
        "verified": True,
        "unverified_fields": [
            "2026-12 官方代理购电分项电价原表",
            "发改能源规〔2025〕1656号后市场化衔接细则",
        ],
        "doc_no": "浙发改价格〔2026〕112号",
        "written_date": "2026-05-28",
        "effective_from": "2026-07-01",
        "effective_to": "至下一版分时电价政策替代（原浙发改价格〔2024〕21号同时废止）",
        "regulatory_period_version": "第四监管周期（2026–2028），自 2026-07-01 执行",
        "user_identity": "agency",
        "user_identities_supported": ["agency", "agency_1p5"],
        "user_identity_enum": list(ALLOWED_USER_IDENTITIES),
        "user_class": "大工业（强制全年执行）；一般工商业（可选执行，选定后 12 个月内不变）",
        "user_class_groups": ["two_part"],
        "voltage_level": "工商业代理购电用户（具体电压档随月度代理购电表）",
        "season_months": {
            "spring_autumn": [2, 3, 4, 5, 6, 9, 10, 11],
            "summer_winter": [1, 7, 8, 12],
        },
        "holiday_rule": "春节、劳动节、国庆节假期前三天 09:00–15:00 执行深谷（倍率 0.2，静态日历不展开，由 apply_special_overrides 传 holiday_deep_valley=True 触发）",
        "segments": [
        {"months": [2, 3, 4, 5, 6, 9, 10, 11], "period_type": "谷", "start": "00:00", "end": "07:00", "override": False},
        {"months": [2, 3, 4, 5, 6, 9, 10, 11], "period_type": "谷", "start": "11:00", "end": "14:00", "override": False},
        {"months": [2, 3, 4, 5, 6, 9, 10, 11], "period_type": "峰", "start": "16:00", "end": "23:00", "override": False},
        {"months": [1, 7, 8, 12], "period_type": "谷", "start": "00:00", "end": "07:00", "override": False},
        {"months": [1, 7, 8, 12], "period_type": "谷", "start": "11:00", "end": "14:00", "override": False},
        {"months": [1, 7, 8, 12], "period_type": "峰", "start": "16:00", "end": "18:00", "override": False},
        {"months": [1, 7, 8, 12], "period_type": "峰", "start": "22:00", "end": "23:00", "override": False},
        {"months": [1, 7, 8, 12], "period_type": "尖峰", "start": "18:00", "end": "22:00", "override": False},
        ],
        "default_unassigned_period": "平",
        "ratios": {"尖峰": 2.05, "峰": 1.85, "平": 1.0, "谷": 0.4, "深谷": 0.2},
        "floating_components": ZJ_FLOATING_COMPONENTS,
        "floating_base_note": "上网（代理购电）电价 + 线损折价 + 系统运行费参与浮动；电度输配电价与政府性基金及附加不浮动；agency_price 代表上网（代理购电）价只计一次，禁止重复累加",
        "capacity_charge": {
            "participates_in_tou_float": False,
            "note": "容（需）量电费单独计收，不参与分时浮动",
        },
        "source_url": "https://fzggw.zj.gov.cn/col/col1229123351/art/2026/art_8282044c7b1b469c82f5fd9d2c27a41d.html",
        "source_level": "层级A",
        "holiday_deep_valley_rule": {
            "holidays": ["春节", "劳动节", "国庆节"],
            "days_scope": "假期前三天",
            "start": "09:00",
            "end": "15:00",
            "deep_valley_ratio": 0.2,
        },
        "entry_only_note": "可选模板，不进入默认模型与 README 主数字，不参与跨省最大峰谷价差排名",
    },
    "gd_331": {
        "province": "广东省（不含深圳市）",
        "schema_version": "1.0",
        "template_status": "verified",
        "verified": True,
        "unverified_fields": [
            "2026-12 官方分电压等级代理购电分项电价原表",
            "现货市场运行后市场化用户分时衔接细则",
        ],
        "excluded_cities": ["深圳", "深圳市"],
        "draft_lineage": {
            "current_policy_doc_no": "粤发改价格〔2021〕331号",
            "version_slot": "粤发改价格〔2021〕331号（2026-05 征求意见稿未生效、参数不录入，仅留版本位与文号线索）",
            "draft_status": "征求意见稿（参数未核、严禁录入现行模板）",
            "draft_url": "http://drc.gd.gov.cn/djysf/content/mpost_4903066.html",
        },
        "doc_no": "粤发改价格〔2021〕331号",
        "effective_from": "2021-10-01",
        "effective_to": "现行有效（修订征求意见稿未生效）",
        "regulatory_period_version": "第四监管周期（2026–2028）代理购电衔接说明；分时框架沿用 331 号文",
        "user_identity": "agency",
        "user_identities_supported": ["agency", "agency_1p5"],
        "user_identity_enum": list(ALLOWED_USER_IDENTITIES),
        "user_class": "大工业用户 + 普通工业专用变压器用户（不含深圳市）；直接参与市场用户另按市场化规则",
        "user_class_groups": ["two_part"],
        "voltage_level": "按月度代理购电表电压分档",
        "season_months": {
            "all_year": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
            "july_aug_sep_tip": [7, 8, 9],
        },
        "holiday_rule": "331 号文无统一行政节假日深谷；其他月份高温尖峰触发以日最高气温 ≥35℃（广州次日气象预报）为条件，由 apply_special_overrides 的 is_high_temp 参数控制",
        "segments": [
        {"months": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], "period_type": "谷", "start": "00:00", "end": "08:00", "override": False},
        {"months": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], "period_type": "峰", "start": "10:00", "end": "12:00", "override": False},
        {"months": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], "period_type": "峰", "start": "14:00", "end": "19:00", "override": False},
        {"months": [7, 8, 9], "period_type": "尖峰", "start": "11:00", "end": "12:00", "override": True},
        {"months": [7, 8, 9], "period_type": "尖峰", "start": "15:00", "end": "17:00", "override": True},
        ],
        "default_unassigned_period": "平",
        "ratios": {"尖峰": 2.125, "峰": 1.7, "平": 1.0, "谷": 0.38},
        "peak_on_tip_markup_ratio": 0.25,
        "floating_components": GD_FLOATING_COMPONENTS,
        "floating_base_note": "代理购电用户电价不含政府性基金及附加：代理购电价 + 上网线损 + 电度输配电价 + 系统运行费全部参与浮动；基金与容需量基本电费不浮动",
        "capacity_charge": {
            "participates_in_tou_float": False,
            "note": "基本电费（容需量电费）按变压器容量或最大需量另计，不参与峰谷浮动",
        },
        "source_url": "https://drc.gd.gov.cn/ywtz/content/post_3500421.html",
        "source_level": "层级A",
        "high_temp_tip_rule": {
            "months": [1, 2, 3, 4, 5, 6, 10, 11, 12],
            "temperature_threshold_celsius": 35.0,
            "reference_forecast": "广州市次日最高气温气象预报",
            "tip_windows": [("11:00", "12:00"), ("15:00", "17:00")],
            "tip_ratio": 2.125,
        },
        "entry_only_note": "可选模板（不含深圳），不进入默认模型与 README 主数字，不参与跨省最大峰谷价差排名",
    },
    "sd_68": {
        "province": "山东省",
        "schema_version": "1.0",
        "template_status": "verified",
        "verified": True,
        "unverified_fields": [
            "极端天气或供需紧张时提前公告临时调整未静态展开",
            "2026-12 官方代理购电分项电价原表",
        ],
        "doc_no": "鲁发改价格函〔2026〕68号",
        "effective_from": "2026-10-01",
        "effective_to": "按监管周期及后续调整文件执行（2026-10-01 起新时段表）",
        "regulatory_period_version": "第四监管周期（2026–2028），2026-10-01 起执行",
        "user_identity": "agency",
        "user_identities_supported": ["agency", "agency_1p5"],
        "user_identity_enum": list(ALLOWED_USER_IDENTITIES),
        "user_class": "工商业代理购电用户（具体分时执行范围按鲁发改价格函〔2026〕68号）",
        "user_class_groups": ["two_part"],
        "voltage_level": "按月度代理购电表电压分档",
        "season_months": {
            "season_1_2_12": [1, 2, 12],
            "season_3_6": [3, 4, 5, 6],
            "season_7_8": [7, 8],
            "season_9_11": [9, 10, 11],
        },
        "holiday_rule": "静态时段表按月份分组，节假日临时时段调整公告须由调用方核对官方临时通知后显式传入覆盖，未内置未经核实节假日假设",
        "segments": [
        {"months": [1, 2, 12], "period_type": "谷", "start": "02:00", "end": "06:00", "override": False},
        {"months": [1, 2, 12], "period_type": "谷", "start": "10:00", "end": "11:00", "override": False},
        {"months": [1, 2, 12], "period_type": "谷", "start": "14:00", "end": "15:00", "override": False},
        {"months": [1, 2, 12], "period_type": "深谷", "start": "11:00", "end": "14:00", "override": False},
        {"months": [1, 2, 12], "period_type": "峰", "start": "07:00", "end": "09:00", "override": False},
        {"months": [1, 2, 12], "period_type": "峰", "start": "19:00", "end": "21:00", "override": False},
        {"months": [1, 2, 12], "period_type": "尖峰", "start": "16:00", "end": "19:00", "override": False},
        {"months": [3, 4, 5, 6], "period_type": "谷", "start": "08:00", "end": "10:00", "override": False},
        {"months": [3, 4, 5, 6], "period_type": "谷", "start": "14:00", "end": "15:00", "override": False},
        {"months": [3, 4, 5, 6], "period_type": "深谷", "start": "10:00", "end": "14:00", "override": False},
        {"months": [3, 4, 5, 6], "period_type": "峰", "start": "22:00", "end": "23:00", "override": False},
        {"months": [3, 4, 5, 6], "period_type": "尖峰", "start": "17:00", "end": "22:00", "override": False},
        {"months": [7, 8], "period_type": "谷", "start": "01:00", "end": "06:00", "override": False},
        {"months": [7, 8], "period_type": "峰", "start": "16:00", "end": "17:00", "override": False},
        {"months": [7, 8], "period_type": "峰", "start": "22:00", "end": "23:00", "override": False},
        {"months": [7, 8], "period_type": "尖峰", "start": "17:00", "end": "22:00", "override": False},
        {"months": [9, 10, 11], "period_type": "谷", "start": "09:00", "end": "11:00", "override": False},
        {"months": [9, 10, 11], "period_type": "谷", "start": "14:00", "end": "15:00", "override": False},
        {"months": [9, 10, 11], "period_type": "深谷", "start": "11:00", "end": "14:00", "override": False},
        {"months": [9, 10, 11], "period_type": "峰", "start": "16:00", "end": "17:00", "override": False},
        {"months": [9, 10, 11], "period_type": "峰", "start": "20:00", "end": "22:00", "override": False},
        {"months": [9, 10, 11], "period_type": "尖峰", "start": "17:00", "end": "20:00", "override": False},
        ],
        "default_unassigned_period": "平",
        "ratios": {"尖峰": 2.0, "峰": 1.7, "平": 1.0, "谷": 0.3, "深谷": 0.1},
        "floating_components": SD_FLOATING_COMPONENTS,
        "floating_base_note": "代理购电价 + 线损折价 + 系统运行费 + 容量补偿电价（度电折价）参与浮动；电度输配电价与政府性基金及附加不浮动；容量补偿度电价与 capacity_charge 容需量基本电费分字段管理，后者永不浮动",
        "capacity_charge": {
            "participates_in_tou_float": False,
            "note": "容需量基本电费单列（元/kW·月或元/kVA·月），不参与峰谷浮动；与按度电折价计入浮动基数的容量补偿电价严格区分",
        },
        "source_url": "http://fgw.shandong.gov.cn/art/2026/9/7/art_306787_87709.html",
        "source_level": "层级A",
        "entry_only_note": "可选模板，不进入默认模型与 README 主数字，不参与跨省最大峰谷价差排名",
    },
    "ln_441": {
        "province": "辽宁省",
        "schema_version": "1.0",
        "template_status": "experimental",
        "verified": False,
        "unverified_fields": [
            "441 号文官方 PDF 原件在线下载逐字复核与现行有效性确认",
            "441 制度浮动基数（代理价+线损+电度输配）与 2026-12 实际表（仅代理价浮动）冲突裁决",
            "尖峰执行月份（层级C多源口径不一，本模板按 7、8 月设置须回原件确认）与是否设深谷",
        ],
        "base_conflict_unresolved": True,
        "base_conflict_note": (
            "冲突未解：辽发改价格〔2023〕441号制度口径为代理购电价+上网线损+电度输配电价参与浮动，"
            "而 2026-12 实际电价表（层级B镜像）实测仅代理购电价 0.301044 元/kWh 参与浮动；"
            "禁止把 2026-12 单月表口径回填成 441 号文制度条款，亦禁止把 441 制度基数冒充 2026-12 实测浮动基数。"
        ),
        "doc_no": "辽发改价格〔2023〕441号",
        "related_docs_not_for_industrial_tou": ["辽发改价格〔2025〕898号（居民电采暖峰谷分时文件，非工商业依据，不得误录）"],
        "effective_from": "2023-09-01",
        "effective_to": "现行目录登记有效，具体条款以 441 号文 PDF 原件复核为准",
        "regulatory_period_version": "第四监管周期（2026–2028）运行环境；分时制度源自 2023 年 441 号文",
        "user_identity": "agency",
        "user_identities_supported": ["agency", "agency_1p5"],
        "user_identity_enum": list(ALLOWED_USER_IDENTITIES),
        "user_class": "100kVA 及以上工商业用户（代理购电口径）",
        "user_class_groups": ["two_part"],
        "voltage_level": "不满1kV、1–10(20)kV、110(66)kV、220kV 及以上，区分单一制与两部制",
        "season_months": {
            "non_tip_months_draft_assumption": [2, 3, 4, 5, 6, 9, 10, 11],
            "tip_months_draft_assumption": [1, 7, 8, 12],
        },
        "holiday_rule": "441 号文节假日条款原件未核，不内置行政节假日深谷规则",
        "segments": [
            {"season_group": "ln_non_tip_draft", "user_class_group": "two_part", "months": [2, 3, 4, 5, 6, 9, 10, 11], "period_type": "峰", "start": "07:30", "end": "10:30", "override": False},
            {"season_group": "ln_non_tip_draft", "user_class_group": "two_part", "months": [2, 3, 4, 5, 6, 9, 10, 11], "period_type": "峰", "start": "16:00", "end": "21:00", "override": False},
            {"season_group": "ln_non_tip_draft", "user_class_group": "two_part", "months": [2, 3, 4, 5, 6, 9, 10, 11], "period_type": "谷", "start": "11:30", "end": "12:30", "override": False},
            {"season_group": "ln_non_tip_draft", "user_class_group": "two_part", "months": [2, 3, 4, 5, 6, 9, 10, 11], "period_type": "谷", "start": "22:00", "end": "24:00", "override": False},
            {"season_group": "ln_non_tip_draft", "user_class_group": "two_part", "months": [2, 3, 4, 5, 6, 9, 10, 11], "period_type": "谷", "start": "00:00", "end": "05:00", "override": False},
            {"season_group": "ln_tip_months_draft", "user_class_group": "two_part", "months": [1, 7, 8, 12], "period_type": "峰", "start": "07:30", "end": "10:30", "override": False},
            {"season_group": "ln_tip_months_draft", "user_class_group": "two_part", "months": [1, 7, 8, 12], "period_type": "峰", "start": "16:00", "end": "17:00", "override": False},
            {"season_group": "ln_tip_months_draft", "user_class_group": "two_part", "months": [1, 7, 8, 12], "period_type": "峰", "start": "19:00", "end": "21:00", "override": False},
            {"season_group": "ln_tip_months_draft", "user_class_group": "two_part", "months": [1, 7, 8, 12], "period_type": "尖峰", "start": "17:00", "end": "19:00", "override": True},
            {"season_group": "ln_tip_months_draft", "user_class_group": "two_part", "months": [1, 7, 8, 12], "period_type": "谷", "start": "11:30", "end": "12:30", "override": False},
            {"season_group": "ln_tip_months_draft", "user_class_group": "two_part", "months": [1, 7, 8, 12], "period_type": "谷", "start": "22:00", "end": "24:00", "override": False},
            {"season_group": "ln_tip_months_draft", "user_class_group": "two_part", "months": [1, 7, 8, 12], "period_type": "谷", "start": "00:00", "end": "05:00", "override": False},
        ],
        "segments_draft_note": (
            "experimental 多源时段草稿（仅按引用 441 号文的残片时段组构建，尖峰月份存在多源冲突）："
            "须直接核对 441 号官方 PDF 原件后才可用于测算，未核验前仅供接口联调"
        ),
        "default_unassigned_period": "平",
        "ratios": {"尖峰": 1.875, "峰": 1.5, "平": 1.0, "谷": 0.5},
        "floating_components": LN_441_FLOATING_COMPONENTS,
        "floating_base_note": "制度字段按 441 号文「代理购电价+线损+电度输配」登记；2026-12 实测仅代理价浮动属另一未解口径，只能通过快照参数显式传入并带月份与来源层级",
        "capacity_charge": {
            "participates_in_tou_float": False,
            "note": "容需量基本电费（元/kW·月或元/kVA·月，两部制按电压等级 38.4/24、36.8/23、35.2/22）单列永不浮动，详见 2026-12 快照样本",
        },
        "source_url": "https://fgw.ln.gov.cn/fgw/attachDir/2023/08/2023083018080273479.pdf",
        "official_effective_catalog_url": "https://fgw.ln.gov.cn/fgw/zc/zxzc/2024061116153017150/index.shtml",
        "source_level": "experimental（441 制度层级A线索 + 时段层级C多源冲突 + 2026-12 快照层级B镜像）",
        "snapshot_2026_12": {
            "snapshot_month": "2026-12",
            "source_level": "层级B",
            "source_name": "2026年12月国网辽宁省电力有限公司代理购电工商业用户电价表（energydc.cn 层级B转录）",
            "url": "https://energydc.cn/policy/liaoning/2026-12/8c38d03b-ec86-11f1-9e8d-da393c72a1ff",
            "floating_components": LN_SNAPSHOT_FLOATING_COMPONENTS,
            "ratios": {"尖峰": 1.875, "峰": 1.5, "平": 1.0, "谷": 0.5},
            "rows": [
        {"user_class": "单一制", "voltage_level": "不满1千伏", "flat_price": 0.677434, "agency_price": 0.301044, "line_loss": 0.011384, "transmission_energy": 0.233000, "fund": 0.026825, "system_op": 0.105181, "non_float_yuan_per_kwh": 0.376390, "published_tip_yuan": 0.940848, "published_peak_yuan": 0.827956, "published_valley_yuan": 0.526912, "max_demand_yuan_per_kw_month": None, "transformer_capacity_yuan_per_kva_month": None},
        {"user_class": "单一制", "voltage_level": "1–10(20)千伏", "flat_price": 0.656334, "agency_price": 0.301044, "line_loss": 0.011384, "transmission_energy": 0.211900, "fund": 0.026825, "system_op": 0.105181, "non_float_yuan_per_kwh": 0.355290, "published_tip_yuan": 0.919748, "published_peak_yuan": 0.806856, "published_valley_yuan": 0.505812, "max_demand_yuan_per_kw_month": None, "transformer_capacity_yuan_per_kva_month": None},
        {"user_class": "单一制", "voltage_level": "110(66)千伏", "flat_price": 0.632534, "agency_price": 0.301044, "line_loss": 0.011384, "transmission_energy": 0.188100, "fund": 0.026825, "system_op": 0.105181, "non_float_yuan_per_kwh": 0.331490, "published_tip_yuan": 0.895948, "published_peak_yuan": 0.783056, "published_valley_yuan": 0.482012, "max_demand_yuan_per_kw_month": None, "transformer_capacity_yuan_per_kva_month": None},
        {"user_class": "单一制", "voltage_level": "220千伏及以上", "flat_price": 0.585434, "agency_price": 0.301044, "line_loss": 0.011384, "transmission_energy": 0.141000, "fund": 0.026825, "system_op": 0.105181, "non_float_yuan_per_kwh": 0.284390, "published_tip_yuan": 0.848848, "published_peak_yuan": 0.735956, "published_valley_yuan": 0.434912, "max_demand_yuan_per_kw_month": None, "transformer_capacity_yuan_per_kva_month": None},
        {"user_class": "两部制", "voltage_level": "不满1千伏", "flat_price": 0.562634, "agency_price": 0.301044, "line_loss": 0.011384, "transmission_energy": 0.118200, "fund": 0.026825, "system_op": 0.105181, "non_float_yuan_per_kwh": 0.261590, "published_tip_yuan": 0.826048, "published_peak_yuan": 0.713156, "published_valley_yuan": 0.412112, "max_demand_yuan_per_kw_month": 38.4, "transformer_capacity_yuan_per_kva_month": 24.0},
        {"user_class": "两部制", "voltage_level": "1–10(20)千伏", "flat_price": 0.549734, "agency_price": 0.301044, "line_loss": 0.011384, "transmission_energy": 0.105300, "fund": 0.026825, "system_op": 0.105181, "non_float_yuan_per_kwh": 0.248690, "published_tip_yuan": 0.813148, "published_peak_yuan": 0.700256, "published_valley_yuan": 0.399212, "max_demand_yuan_per_kw_month": 38.4, "transformer_capacity_yuan_per_kva_month": 24.0},
        {"user_class": "两部制", "voltage_level": "110(66)千伏", "flat_price": 0.528434, "agency_price": 0.301044, "line_loss": 0.011384, "transmission_energy": 0.084000, "fund": 0.026825, "system_op": 0.105181, "non_float_yuan_per_kwh": 0.227390, "published_tip_yuan": 0.791848, "published_peak_yuan": 0.678956, "published_valley_yuan": 0.377912, "max_demand_yuan_per_kw_month": 36.8, "transformer_capacity_yuan_per_kva_month": 23.0},
        {"user_class": "两部制", "voltage_level": "220千伏及以上", "flat_price": 0.501534, "agency_price": 0.301044, "line_loss": 0.011384, "transmission_energy": 0.057100, "fund": 0.026825, "system_op": 0.105181, "non_float_yuan_per_kwh": 0.200490, "published_tip_yuan": 0.764948, "published_peak_yuan": 0.652056, "published_valley_yuan": 0.351012, "max_demand_yuan_per_kw_month": 35.2, "transformer_capacity_yuan_per_kva_month": 22.0},
            ],
            "constant_spread_notes": {
                "peak_valley_diff_yuan_per_kwh": 0.301044,
                "tip_valley_diff_yuan_per_kwh_rounded": 0.413936,
                "usage_note": "仅作 2026-12 单月分项电价快照回归样本，单月价差不年化，不参与跨省排名",
            },
        },
        "entry_only_note": "experimental 可选模板，verified=False、used_in_model=False，不进默认模型、不进 README 主数字、不参与跨省排名",
    },
}
PROVINCE_TEMPLATE_KEYS = tuple(PROVINCE_TEMPLATES.keys())


def _hhmm_to_min(text: str, *, is_end: bool = False) -> int:
    parts = str(text).strip().split(":")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise ValueError(f"非法 HH:MM 时间: {text!r}")
    h, m = int(parts[0]), int(parts[1])
    if m != 0 and m != 30:
        raise ValueError(f"仅支持整点或半点边界: {text!r}")
    total = h * 60 + m
    if is_end and total == 0:
        return 1440
    if total < 0 or total > 1440 or (total == 1440 and not is_end):
        raise ValueError(f"时间超出 00:00–24:00 范围: {text!r}")
    return total


def validate_province_key(province_or_key: str, city: str | None = None) -> str:
    """校验模板键与城市范围，拦截深圳套广东或不存在的键。"""
    raw_prov = str(province_or_key).strip()
    if "深圳" in raw_prov or (city and "深圳" in str(city)):
        raise ValueError("深圳不适用广东不含深圳峰谷分时模板（深圳分时电价待核，严禁套用广东数值）")
    key = raw_prov
    aliases = {
        "上海": "sh_50", "上海市": "sh_50",
        "浙江": "zj_112", "浙江省": "zj_112",
        "广东": "gd_331", "广东省": "gd_331", "广东省（不含深圳市）": "gd_331",
        "山东": "sd_68", "山东省": "sd_68",
        "辽宁": "ln_441", "辽宁省": "ln_441",
    }
    key = aliases.get(key, key)
    if key not in PROVINCE_TEMPLATES:
        raise KeyError(f"未登记的五省可选模板键: {province_or_key!r}")
    return key


def get_province_template(province_or_key: str, city: str | None = None, user_identity: str = "agency") -> dict:
    """返回只读语义上的模板字典（返回深拷贝防外部误改常量），并执行范围校验。"""
    import copy

    key = validate_province_key(province_or_key, city)
    uid = str(user_identity).strip()
    if uid not in ALLOWED_USER_IDENTITIES:
        raise ValueError(f"非法 user_identity={uid!r}，允许值为 {ALLOWED_USER_IDENTITIES}")
    tpl = copy.deepcopy(PROVINCE_TEMPLATES[key])
    tpl["active_user_identity"] = uid
    return tpl


def expand_half_hour_slots(
    province_or_key: str,
    month: int,
    *,
    user_class_group: str = "two_part",
) -> list[tuple[str, str, str, float]]:
    """将指定月份时段展开为 48 个半小时互斥无空洞槽位：(start, end, period_type, ratio)。"""
    if not (1 <= int(month) <= 12):
        raise ValueError(f"month 须在 1–12 内，收到 {month}")
    tpl = get_province_template(province_or_key)
    if user_class_group not in tpl["user_class_groups"]:
        raise ValueError(f"{province_or_key} 不支持 user_class_group={user_class_group!r}")
    n = 48
    labels: list[str | None] = [None] * n
    occupied = [False] * n
    default_label = tpl.get("default_unassigned_period", "平")
    # 辽宁草稿尖峰月显式给出 07:30–10:30 等半小时对齐段，无半点外偏移（07:30 是半小时对齐）
    for seg in tpl["segments"]:
        if seg.get("override") or user_class_group and seg.get("user_class_group", user_class_group) != user_class_group:
            continue
        if int(month) not in seg["months"]:
            continue
        s = _hhmm_to_min(seg["start"]) // 30
        e = _hhmm_to_min(seg["end"], is_end=True) // 30
        for i in range(s, e):
            if occupied[i]:
                raise AssertionError(f"模板 {province_or_key} 非覆盖时段重叠于月 {month} 槽 {i}")
            occupied[i] = True
            labels[i] = seg["period_type"]
    for i in range(n):
        if labels[i] is None:
            labels[i] = default_label
    for seg in tpl["segments"]:
        if not seg.get("override") or seg.get("user_class_group", user_class_group) != user_class_group:
            continue
        if int(month) not in seg["months"]:
            continue
        s = _hhmm_to_min(seg["start"]) // 30
        e = _hhmm_to_min(seg["end"], is_end=True) // 30
        for i in range(s, e):
            labels[i] = seg["period_type"]

    if key_or(tpl) == "sh_50":
        ratios = _sh_ratios_for(month, user_class_group)
    else:
        ratios = tpl["ratios"]
    out: list[tuple[str, str, str, float]] = []
    for i in range(n):
        hh1, mm1 = divmod(i * 30, 60)
        hh2, mm2 = divmod((i + 1) * 30, 60)
        ptype = str(labels[i])
        out.append((f"{hh1:02d}:{mm1:02d}", f"{hh2:02d}:{mm2:02d}", ptype, float(ratios[ptype])))
    return out


def key_or(tpl: dict) -> str:
    for k, v in PROVINCE_TEMPLATES.items():
        if v is tpl or v["doc_no"] == tpl.get("doc_no"):
            return k
    return ""


def _sh_ratios_for(month: int, user_class_group: str) -> dict[str, float]:
    r = PROVINCE_TEMPLATES["sh_50"]["ratios"]
    if user_class_group == "single_part":
        src = r["single_part_summer_winter"] if int(month) in (1, 7, 8, 9, 12) else r["single_part_other"]
        return {"尖峰": 0.0, "峰": src["峰"], "平": 1.0, "谷": src["谷"], "深谷": 0.2}
    other = r["sh_other_two_peak_override"]
    peak_r = other["peak_ratio"] if int(month) in (2, 3, 4, 5, 6, 10, 11) else r["two_part"]["峰"]
    valley_r = other["valley_ratio"] if int(month) in (2, 3, 4, 5, 6, 10, 11) else r["two_part"]["谷"]
    return {
        "尖峰": r["two_part"]["尖峰"],
        "峰": peak_r,
        "平": r["two_part"]["平"],
        "谷": valley_r,
        "深谷": r["two_part"]["深谷"],
    }


def apply_special_overrides(
    province_or_key: str,
    month: int,
    slots: list[tuple[str, str, str, float]] | None = None,
    *,
    user_class_group: str = "two_part",
    is_large_industrial: bool = True,
    holiday_deep_valley: bool = False,
    is_high_temp: bool = False,
    is_rest_day_deep_valley_window: bool = False,
) -> list[tuple[str, str, str, float]]:
    """应用节假日深谷或高温尖峰覆盖；非大工业或普通日期保持原时段不变。"""
    key = validate_province_key(province_or_key)
    base = list(slots) if slots is not None else expand_half_hour_slots(
        key, month, user_class_group=user_class_group
    )
    if key == "sh_50":
        # 仅大工业享受深谷；非大工业即使传入 holiday_deep_valley 也保持原时段不变
        if not is_large_industrial or user_class_group == "single_part":
            return base
        if holiday_deep_valley or is_rest_day_deep_valley_window:
            deep_ratio = PROVINCE_TEMPLATES[key]["deep_valley_rule"]["deep_valley_ratio"]
            out = []
            for s, e, ptype, _ in base:
                s_m = _hhmm_to_min(s)
                in_win = (0 <= s_m < 360) or (1320 <= s_m < 1440)
                out.append((s, e, "深谷", deep_ratio) if in_win else (s, e, ptype, _sh_ratios_for(month, user_class_group).get(ptype, 1.0)))
            return out
        return base
    if key == "zj_112":
        if not holiday_deep_valley:
            return base
        out = []
        for s, e, ptype, r in base:
            s_m = _hhmm_to_min(s)
            if 540 <= s_m < 900:
                out.append((s, e, "深谷", 0.2))
            else:
                out.append((s, e, ptype, r))
        return out
    if key == "gd_331":
        if not is_high_temp or int(month) in (7, 8, 9):
            return base
        ratios = PROVINCE_TEMPLATES[key]["ratios"]
        out = []
        for s, e, ptype, r in base:
            s_m = _hhmm_to_min(s)
            in_tip = (660 <= s_m < 720) or (900 <= s_m < 1020)
            out.append((s, e, "尖峰", ratios["尖峰"]) if in_tip else (s, e, ptype, r))
        return out
    return base


def compute_prices_from_components(
    province_or_key: str,
    components: dict,
    period_type: str,
    *,
    city: str | None = None,
    user_identity: str = "agency",
    month: int | None = None,
    user_class_group: str = "two_part",
    capacity_charge: float | None = None,
    use_snapshot_base: bool = False,
    snapshot_meta: dict | None = None,
) -> dict:
    """按分项浮动布尔集合计算分时电价：终端价 = non_float + multiplier × base_float。

    - agency_price 分项按 user_identity 处理：agency 取 1 倍，agency_1p5 取 1.5 倍（仅放大代理购电分项）。
    - capacity_charge 若提供则强制并入 non_float 且永不进入 base_float。
    - 辽宁快照口径须显式 use_snapshot_base=True 且 snapshot_meta 含 snapshot_month='2026-12' 与 source_level='层级B'。
    - 单月样本价差禁止年化，本函数不做任何年化换算。
    """
    key = validate_province_key(province_or_key, city)
    uid = str(user_identity).strip()
    if uid == "direct_market":
        raise ValueError("直接参与市场交易用户不静默套用行政分时模板，请使用市场化结算规则")
    if uid not in SUPPORTED_PRICE_USER_IDENTITIES:
        raise ValueError(f"价格计算不支持 user_identity={uid!r}，仅支持 agency 或 agency_1p5")
    tpl = get_province_template(key)
    floating_flags = dict(tpl["floating_components"])
    tpl_ratios = tpl["ratios"]
    if use_snapshot_base:
        if key != "ln_441":
            raise ValueError("快照浮动基数口径仅为辽宁 2026-12 experimental 回归样本设置")
        if not isinstance(snapshot_meta, dict) or snapshot_meta.get("snapshot_month") != "2026-12" or snapshot_meta.get("source_level") != "层级B":
            raise ValueError("use_snapshot_base=True 必须提供 snapshot_meta 且含 snapshot_month='2026-12'、source_level='层级B'")
        floating_flags = dict(tpl["snapshot_2026_12"]["floating_components"])
        tpl_ratios = tpl["snapshot_2026_12"]["ratios"]

    if key == "sh_50":
        rmap = _sh_ratios_for(month if month is not None else 3, user_class_group)
    else:
        rmap = tpl_ratios
    if period_type not in rmap:
        raise KeyError(f"模板 {key} 无 period_type={period_type!r} 的倍率")

    parts: dict[str, float] = {}
    base_float = 0.0
    non_float = 0.0
    for name, raw in components.items():
        val = float(raw)
        parts[name] = val
        if name == "capacity_charge":
            non_float += val
            continue
        if floating_flags.get(name, False):
            mult_u = 1.5 if (name == "agency_price" and uid == "agency_1p5") else 1.0
            base_float += mult_u * val
        else:
            non_float += val
    if capacity_charge is not None:
        cc = float(capacity_charge)
        non_float += cc
        parts["capacity_charge"] = cc

    multiplier = float(rmap[period_type])
    period_price = non_float + multiplier * base_float
    flat_price = non_float + 1.0 * base_float
    return {
        "province_template_key": key,
        "period_type": period_type,
        "user_identity": uid,
        "user_identity_label": USER_IDENTITY_LABELS[uid],
        "base_float": round(base_float, 10),
        "non_float": round(non_float, 10),
        "multiplier": multiplier,
        "period_price": round(period_price, 10),
        "flat_price": round(flat_price, 10),
        "parts": parts,
        "uses_snapshot_base": bool(use_snapshot_base),
        "annualized": False,
    }
